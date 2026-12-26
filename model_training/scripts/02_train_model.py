"""Train independent Swin-MoE baselines, restricting model development to train/validation."""
import argparse
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import torch
from torch.nn import functional as F

from risk_swin import RiskNet
from train_heads import digest, PRODUCT_ARRAYS, unpack_head, binary_metrics, ROOT
from taskbook_split import training_ranges
from lei_dian_contract import make_frame

LOCAL = ROOT / "local_outputs"
WINDOWS = {"1h_3h": [(0, 4), (0, 12)],
           "3h_8": [(k, k+12) for k in range(0, 96, 12)],
           "1h_24": [(k, k+4) for k in range(0, 96, 4)]}


def save(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False)+"\n", encoding="utf8")


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def load_inputs(path):
    q = read(path / "data_quality.json")
    names = ["features.npy", "origins.npz", "feature_config.json", "lightning_grid_15min.npz"]
    for name in names:
        require(digest(path / name) == q["sha256"][name], f"输入校验失败 {name}")
    config = read(path / "feature_config.json")
    ranges = training_ranges()
    with np.load(path / "origins.npz") as origins:
        for name in ("train", "validation"):
            lo, hi = ranges[name]
            require(np.array_equal(np.flatnonzero(origins[name]), np.arange(lo, hi)), "时间掩码错误")
    features = np.load(path / "features.npy", mmap_mode="r")
    require(features.shape == (2784, 65, 71, 25), "特征形状错误")
    source = dict(pipeline=q["pipeline"], columns=[c["name"] for c in config["columns"]],
                  hashes={n: q["sha256"][n] for n in names})
    return features, np.load(path / names[-1]), source


def targets(archive, product, start, stop):
    """Produce H x Y x X maps per origin with identical half-open windows."""
    windows = WINDOWS[product]
    key = PRODUCT_ARRAYS[product][0]
    packed = archive[key][:, start:stop]
    truth = unpack_head(packed).reshape(len(windows), -1, 65, 71).transpose(1, 0, 2, 3)
    end = stop-1+windows[-1][1]
    counts = archive["lightning_count"][start:end]
    peak = archive["max_abs_current_ka"][start:end]
    n = stop-start
    y = np.empty((n, 3, len(windows), 65, 71), np.float32)
    y[:, 0] = truth
    for j, (a, b) in enumerate(windows):
        y[:, 1, j] = sum(counts[i:i+n].astype(np.float32) for i in range(a, b))
        y[:, 2, j] = np.maximum.reduce([peak[i:i+n] for i in range(a, b)])
        require(np.array_equal(y[:, 1, j] > 0, truth[:, j]), f"{product} 标签窗口错误 {j+1}")
    np.log1p(y[:, 1:], out=y[:, 1:])
    return torch.from_numpy(y)


def origins_for(smoke):
    ranges = training_ranges()
    return {name: (a, min(b, a+32) if smoke else b)
            for name, (a, b) in ranges.items() if name in ("train", "validation")}


def transform(source, variant):
    if variant != "log":
        return source
    values = source.copy()
    # Feature order pinned by the issue6_v2 input contract.
    np.log1p(values[..., :8], out=values[..., :8])
    return values


def inputs(features, split, device, stats=None, variant="base"):
    lo, hi = split["train"]
    if stats is None:
        train = transform(features[lo:hi], variant)
        stats = dict(mean=train.mean((0, 1, 2), dtype=np.float64).tolist(),
                     std=train.std((0, 1, 2), dtype=np.float64).clip(1e-6).tolist())
        del train
    # At the first three origins, replicate the earliest valid causal snapshot.
    data = {}
    for name, (a, b) in split.items():
        source = transform(features[max(lo, a-3):b], variant)
        t = torch.tensor(source, device=device)
        t.sub_(torch.tensor(stats["mean"], device=device)).div_(torch.tensor(stats["std"], device=device))
        data[name] = (t.permute(0, 3, 1, 2).contiguous(), a-max(lo, a-3))
    return data, stats


def history(data, i, j):
    x, offset = data
    idx = torch.arange(i, j, device=x.device)[:, None] + offset
    return x[(idx + torch.arange(-3, 1, device=x.device)).clamp_min(0)]


def objective(outputs, y, weights):
    z, count, peak, load, aux = outputs
    binary = F.binary_cross_entropy_with_logits(z, y[:, 0], pos_weight=weights[:, None, None])
    # Conditional severity regression, trained only on observed events.
    positives = y[:, 0]
    regress = (F.smooth_l1_loss(count, y[:, 1], reduction="none") +
               F.smooth_l1_loss(peak, y[:, 2], reduction="none"))
    return binary + .1 * (regress*positives).sum()/positives.sum().clamp_min(1) + .01*aux


def validation_metrics(y, prob):
    # Histogram gives exact exceedance counts on the fixed hundredth grid.
    cuts = np.arange(1, 100, dtype=np.float32)/100
    truth = y.ravel().astype(bool)
    bins = np.searchsorted(cuts, prob.ravel(), side="right")
    tp = np.bincount(bins[truth], minlength=100)[::-1].cumsum()[::-1][1:]
    fp = np.bincount(bins[~truth], minlength=100)[::-1].cumsum()[::-1][1:]
    scores = tp / np.maximum(truth.sum()+fp, 1)
    t = float(cuts[scores.argmax()])
    return binary_metrics(y.ravel(), prob.ravel(), t)


def run_product(product, x, archive, out, params, device):
    torch.manual_seed(params["seed"])
    if device.type == "cuda":
        torch.cuda.reset_peak_memory_stats()
    start = time.perf_counter()
    train, val = [targets(archive, product, *params["ranges"][key]).to(device)
                  for key in ("train", "validation")]
    rate = train[:, 0].mean((0, 2, 3))
    require(bool(((rate > 0) & (rate < 1)).all()), "训练样本缺少正类或负类")
    weights = ((1-rate)/rate).sqrt()
    heads = len(WINDOWS[product])
    dense = params.get("variant") == "dense"
    model = RiskNet(heads, dense=dense).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=params["lr"], weight_decay=.01)
    batch, curve, best = params["batch"], [], float("inf")
    path = out / (product+".pt")
    for epoch in range(params["epochs"]):
        model.train()
        losses, loads = [], []
        for i in range(0, len(train), batch):
            j = min(i+batch, len(train))
            optimizer.zero_grad(set_to_none=True)
            outputs = model(history(x["train"], i, j))
            loss = objective(outputs, train[i:j], weights)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
            optimizer.step()
            losses.append(loss.detach()*(j-i))
            loads.append(outputs[3].detach()*(j-i))
        model.eval()
        with torch.no_grad():
            vs = []
            for i in range(0, len(val), batch):
                j = min(i+batch, len(val))
                pred = model(history(x["validation"], i, j))
                vs.append(objective(pred, val[i:j], weights)*(j-i))
            score = float(sum(vs)/len(val))
            require(np.isfinite(score), "验证损失非有限")
            if score < best:
                best, chosen = score, epoch+1
                torch.save(model.state_dict(), path)
                reference = model(history(x["validation"], 0, 1))[0].cpu()
        curve.append(dict(epoch=epoch+1, train=float(sum(losses)/len(train)), validation=score,
                          routing=(sum(loads)/len(train)).tolist()))
        print(product, curve[-1], flush=True)
    elapsed = time.perf_counter()-start
    version = product+"-"+digest(path)[:12]
    restored = RiskNet(heads, dense=dense).to(device)
    restored.load_state_dict(torch.load(path, map_location=device, weights_only=True))
    restored.eval()
    with torch.no_grad():
        one = restored(history(x["validation"], 0, 1))
        torch.testing.assert_close(one[0].cpu(), reference)
        predictions = [restored(history(x["validation"], i, min(len(val), i+batch)))[:3]
                       for i in range(0, len(val), batch)]
        prob, count, peak = [torch.cat(values).cpu() for values in zip(*predictions)]
    prob = prob.sigmoid().numpy()
    require(prob.shape == (len(val), heads, 65, 71) and np.isfinite(prob).all(), "概率场异常")
    truth = val.cpu().numpy()
    metrics = []
    for j, (a, b) in enumerate(WINDOWS[product]):
        y = truth[:, 0, j]
        record = validation_metrics(y, prob[:, j])
        record.update(head=j+1, window=[a, b], train_positive_rate=float(rate[j]),
                      positive_weight=float(weights[j]))
        for k, name, v in ((1, "count", count), (2, "peak_ka", peak)):
            mask = y > 0
            delta = np.expm1(v[:, j].numpy()[mask])-np.expm1(truth[:, k, j][mask])
            record[name+"_event_mae"] = float(np.abs(delta).mean()) if delta.size else None
        metrics.append(record)
    origin = params["ranges"]["validation"][0]
    stamp = str(archive["frame_times"][origin])
    frame = make_frame(stamp, product, one[0].sigmoid()[0, 0].cpu().tolist(), model_version=version)
    save(out/(product+".json"), frame)
    np.savez_compressed(out/(product+"_preview.npz"), origin=origin, windows=WINDOWS[product],
                        conditional_count=one[1].expm1()[0].cpu().numpy(),
                        conditional_peak_ka=one[2].expm1()[0].cpu().numpy(),
                        observed_count=np.expm1(truth[0, 1]), observed_peak_ka=np.expm1(truth[0, 2]))
    report = dict(product=product, version=version, weights=path.name, sha256=digest(path),
                  parameters=sum(p.numel() for p in model.parameters()), seconds=elapsed,
                  peak_cuda_mib=torch.cuda.max_memory_allocated()/2**20 if device.type=="cuda" else None,
                  epoch=chosen, curve=curve, validation=metrics, reload_verified=True,
                  preview=dict(time=stamp, head=1, frame=product+".json", calibrated=False))
    save(out/(product+"_validation.json"), report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--data", default="issue6_v2")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--lr", type=float, default=.001)
    args = parser.parse_args()
    require(args.run.isidentifier() and args.data.isidentifier(), "请使用本地目录名")
    require(min(args.epochs, args.batch, args.lr) > 0, "超参数须大于零")
    torch.set_num_threads(6)
    torch.backends.cudnn.deterministic = True
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    features, archive, source = load_inputs(LOCAL / args.data)
    out = LOCAL / args.run
    out.mkdir(exist_ok=False)
    split = origins_for(args.smoke)
    data, stats = inputs(features, split, device)
    params = dict(vars(args), ranges=split, normalization=stats, source=source,
                  epochs=1 if args.smoke else args.epochs,
                  python=platform.python_version(), numpy=np.__version__, torch=torch.__version__,
                  device=torch.cuda.get_device_name() if device.type=="cuda" else "cpu",
                  cuda=torch.version.cuda, history=4, test_evaluated=False)
    save(out/"config.json", params)
    print("训练设备", params["device"], split, flush=True)
    reports = {}
    with archive:
        for product in (["1h_3h"] if args.smoke else WINDOWS):
            reports[product] = run_product(product, data, archive, out, params, device)
    save(out/"manifest.json", dict(config=params, products=reports))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, AssertionError) as exc:
        sys.exit(f"训练中止，请检查输入与运行目录。{exc}")
