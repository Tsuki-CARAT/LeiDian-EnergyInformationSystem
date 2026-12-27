"""Post-freeze loss comparisons on one fixed set of three model outputs per product."""

import json
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from precision_metrics import points, scan
from torch import nn

ROOT = Path(__file__).resolve().parents[1]
LOSSES = ("bce", "weighted", "focal", "tversky", "dice")
BINS = (
    1,
    2,
    3,
    4,
    6,
    8,
    12,
    16,
    24,
    32,
    48,
    64,
    96,
    128,
    192,
    256,
    512,
    1024,
    2048,
    4096,
    8192,
    16384,
)
BUDGET = 262144
EPOCHS = 12


def causal_probe():
    torch.manual_seed(2026)
    x = torch.randn(3, 24, 16)
    layers = nn.ModuleList(
        [
            nn.TransformerEncoderLayer(16, 4, dim_feedforward=32, batch_first=True, dropout=0.0)
            for _ in range(2)
        ]
    ).eval()
    mask = torch.ones(24, 24, dtype=torch.bool).triu(1)
    checks = []

    def forward(a):
        for layer in layers:
            w = layer.self_attn(a, a, a, attn_mask=mask, average_attn_weights=False)[1]
            checks.append([float((w.sum(-1) - 1).abs().max()), float(w.triu(1).abs().max())])
            a = layer(a, src_mask=mask)
        return a

    with torch.no_grad():
        changed = x.clone()
        changed[:, 12:] += 100
        delta = float((forward(x)[:, :12] - forward(changed)[:, :12]).abs().max())
    errors = np.max(checks, axis=0).tolist()
    if errors[0] > 1e-6 or errors[1] != 0 or delta != 0:
        raise ValueError("因果检查失败")
    return dict(row_error=errors[0], future_weight=errors[1], prefix_change=delta)


def binary(z, y, case, w):
    b = F.binary_cross_entropy_with_logits(z, y)
    if case == "bce":
        return b
    if case == "weighted":
        return F.binary_cross_entropy_with_logits(z, y, pos_weight=w)
    p = z.sigmoid()
    if case == "focal":
        pt = torch.where(y.bool(), p, 1 - p)
        return (
            (0.25 + 0.5 * y)
            * (1 - pt).square()
            * F.binary_cross_entropy_with_logits(z, y, reduction="none")
        ).mean()
    if case not in ("dice", "tversky"):
        raise ValueError("分类损失名称错误")
    alpha = 0.5 if case == "dice" else 0.7
    tp = (p * y).sum()
    return b + 0.2 * (
        1 - (tp + 1) / (tp + alpha * (p * (1 - y)).sum() + (1 - alpha) * ((1 - p) * y).sum() + 1)
    )


def regression(z, y, case, bins):
    if case == "DFL":
        right = torch.searchsorted(bins, y.contiguous()).clamp(1, len(bins) - 1)
        lft = right - 1
        t = ((y - bins[lft]) / (bins[right] - bins[lft])).clamp(0, 1)

        def ce(i):
            return F.cross_entropy(z, i, reduction="none")

        return ((1 - t) * ce(lft) + t * ce(right)).mean(), z.softmax(1) @ bins
    if case == "L1":
        log_y = F.softplus(z[:, 0])
        return F.smooth_l1_loss(log_y, y.log1p()), log_y.expm1()
    mean = F.softplus(z[:, 0]) + 1e-4
    shape = F.softplus(z[:, 1]) + 1e-4
    if case == "NB":
        dist = torch.distributions.NegativeBinomial(
            total_count=shape, logits=mean.log() - shape.log(), validate_args=False
        )
        return -dist.log_prob(y - 1).mean(), 1 + mean
    if case == "Gamma":
        dist = torch.distributions.Gamma(shape, shape / mean, validate_args=False)
        return -dist.log_prob(y).mean(), mean
    raise ValueError("条件损失名称错误")


def fit(train, valid, case, seed, positive_weight):
    x, y = train
    torch.manual_seed(seed)
    bins = x.new_tensor(BINS)
    size = len(bins) if case == "DFL" else 2 if case in ("Gamma", "NB") else 1
    net = nn.Sequential(nn.Linear(4, 16), nn.SiLU(), nn.Linear(16, size)).to(x.device)
    opt = torch.optim.AdamW(net.parameters(), lr=0.005)
    gen = torch.Generator(device=x.device).manual_seed(seed)

    def compute(z, y):
        if case in LOSSES:
            return binary(z[:, 0], y, case, positive_weight), z[:, 0].sigmoid()
        return regression(z, y, case, bins)

    torch.cuda.synchronize()
    start = time.perf_counter()
    for _ in range(EPOCHS):
        for ids in torch.randperm(len(x), device=x.device, generator=gen).split(8192):
            opt.zero_grad(set_to_none=True)
            loss, _ = compute(net(x[ids]), y[ids])
            loss.backward()
            nn.utils.clip_grad_norm_(net.parameters(), 2.0)
            opt.step()
    torch.cuda.synchronize()
    record = dict(
        loss=case,
        seed=seed,
        n=len(x),
        seconds=time.perf_counter() - start,
        params=sum(p.numel() for p in net.parameters()),
    )
    with torch.no_grad():
        if case in LOSSES:
            results = []
            for a, b in valid:
                p = net(a)[:, 0].sigmoid().cpu().numpy()
                cuts, qual = scan(b, p)
                best = points(cuts)[0]
                results.append(
                    {k: best[k] for k in ("CSI", "FAR", "POD", "HSS", "threshold")}
                    | {k: qual[k] for k in ("brier", "ece")}
                )
            record["heads"] = results
            for k in ("CSI", "FAR", "POD", "HSS", "brier", "ece"):
                vals = [r[k] for r in results]
                record[k] = None if None in vals else float(np.mean(vals))
        else:
            a, b = valid
            _, pred = compute(net(a), b)
            error = (pred - b).double()
            record.update(
                val_n=len(b),
                mae=float(error.abs().mean()),
                rmse=float(error.square().mean().sqrt()),
            )
    return record


def dataset(line, lock, features, archive, part):
    from importlib import import_module

    import issue10_final as final

    export = import_module("04_line_risk")
    a, b = final.training_ranges()[part]
    # #10 uses per-origin causal bias and left-padded training history.
    spec = lock["products"][line]
    stats = lock["normalization"]
    start = max(a - 3, final.TRAIN[0])
    x = torch.from_numpy(final.base.transform(features[start:b], "log")).cuda()
    x.sub_(x.new_tensor(stats["mean"])).div_(x.new_tensor(stats["std"]))
    x = x.permute(0, 3, 1, 2).contiguous()
    x[:, spec["mask_indices"]] = 0
    net = export.Forecast(len(spec["heads"]), spec["variant"])
    net.load_state_dict(
        torch.load(ROOT / spec["component"]["weights"], map_location="cpu", weights_only=True)
    )
    net.cuda().eval()
    prior = None
    if spec["component"]["bias"]:
        maps = final.causal_prior(archive["lightning_count"][: final.TRAIN[1]], final.TRAIN[1])
        prior = torch.from_numpy(maps[a:b] if part == "train" else maps[-1]).cuda()
    count = archive["lightning_count"][a : b + 95].reshape(-1, 4615)
    peak = archive["max_abs_current_ka"][a : b + 95].reshape(-1, 4615)
    frames = b - a
    valid = []
    xs = []
    ys = []
    positive = []
    rng = np.random.default_rng(2026)
    nheads = len(spec["heads"])
    selected = (
        np.sort(rng.choice(nheads * frames * 4615, BUDGET, replace=False))
        if part == "train"
        else None
    )
    step = 128
    with torch.no_grad():
        for lo in range(0, frames, step):
            hi = min(lo + step, frames)
            buf = []
            for i in range(lo, hi, 16):
                j = min(hi, i + 16)
                z, c, p, *_ = net(final.base.history((x, a - start), i, j).contiguous())
                if prior is not None:
                    z = z + (prior[i:j] if part == "train" else prior)
                buf.append(torch.stack((z, c, p), dim=-1).cpu().numpy())
            outputs = np.concatenate(buf).reshape(hi - lo, nheads, 4615, 3)
            for i, h in enumerate(spec["heads"]):
                u, v = h["window"]
                truth = sum(count[lo + k : hi + k].astype(np.int32) for k in range(u, v))
                intensity = np.maximum.reduce([peak[lo + k : hi + k] for k in range(u, v)])
                event = (truth > 0).ravel()
                inputs = np.empty((len(event), 4), np.float32)
                inputs[:, :3] = outputs[:, i].reshape(-1, 3)
                inputs[:, 3] = u / 96
                if part == "train":
                    start_idx = (i * frames + lo) * 4615
                    ids = (
                        selected[(selected >= start_idx) & (selected < start_idx + len(event))]
                        - start_idx
                    )
                    xs.append(inputs[ids])
                    ys.append(event[ids])
                else:
                    if not lo:
                        valid.append([])
                    valid[i].append((inputs, event))
                positive.append(
                    np.column_stack((inputs[event], truth.ravel()[event], intensity.ravel()[event]))
                )

    def gpu(v):
        return torch.as_tensor(v, dtype=torch.float32, device="cuda")

    samples = gpu(np.concatenate(positive))
    if part == "train":
        return (gpu(np.concatenate(xs)), gpu(np.concatenate(ys))), samples
    return [
        (gpu(np.concatenate([a for a, b in seq])), np.concatenate([b for a, b in seq]))
        for seq in valid
    ], samples


def run():
    from issue10_freeze import INPUT, base, load_lock, verify_source

    verify_source()
    lock, _ = load_lock()
    torch.set_num_threads(6)
    torch.backends.cudnn.deterministic = True
    features, archive, source = base.load_inputs(INPUT)
    base.require(source == lock["source"], "数据版本不符")
    report = dict(
        freeze_id=lock["freeze_id"],
        causal=causal_probe(),
        epochs=EPOCHS,
        dfl_bins=BINS,
        products={},
        test_evaluated=False,
    )
    with archive:
        for line in lock["products"]:
            print("开始", line, flush=True)
            tr, pt = dataset(line, lock, features, archive, "train")
            val, pv = dataset(line, lock, features, archive, "validation")
            w = ((1 - tr[1].mean()) / tr[1].mean()).sqrt()
            base.require(
                len(tr[0]) == BUDGET and pt[:, 4].max() <= max(BINS) and pt[:, 4].min() >= 1,
                "训练次数或抽样错误",
            )
            records = []
            for target, cases in [
                ("event", LOSSES),
                ("count", ("L1", "DFL", "NB")),
                ("peak", ("L1", "Gamma")),
            ]:
                a, b = tr, val
                if target != "event":
                    j = 4 if target == "count" else 5
                    a = (pt[:, :4], pt[:, j])
                    b = (pv[:, :4], pv[:, j])
                    if target == "peak":
                        a = tuple(t[pt[:, 5] > 0] for t in a)
                        b = tuple(t[pv[:, 5] > 0] for t in b)
                for case in cases:
                    for seed in (2026, 2027):
                        rec = fit(a, b, case, seed, w)
                        records.append(dict(target=target, **rec))
                    print(
                        line,
                        target,
                        case,
                        records[-1].get("mae", records[-1].get("CSI")),
                        flush=True,
                    )
            report["products"][line] = dict(
                positive_weight=float(w), train_positive=int(tr[1].sum()), rows=records
            )
            del tr, pt, val, pv, a, b
            (base.LOCAL / "extension_progress.json").write_text(
                json.dumps(report, allow_nan=False), encoding="utf8"
            )
    (ROOT / "results/loss_extension.json").write_text(
        json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    try:
        run()
    except (RuntimeError, OSError, ValueError, KeyError) as exc:
        raise SystemExit(f"可选实验停止，请检查本地输入与环境。{exc}") from exc
