"""Score #25 models from their saved state, never forward the test period."""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import torch

from precision_metrics import scan, points, summarize, SEEDS
from train_precision import (Forecast, prepare, base, folder, MASKS, DEVICE,
                             BATCH, VAL, TRAIN, RUNS, digest)

N = (VAL[1]-VAL[0])*4615
WATCH = ("tp", "fp", "fn", "tn")
HERE = Path(__file__).resolve().parent


def model_path(root, variant, line, seed):
    if variant == "ref":
        return base.LOCAL/f"issue9_log_{seed}"/(line+".pt")
    return folder(root, variant, line, seed)/"model.pt"


def records(root, variant, line, seed):
    if variant == "ref":
        path = model_path(root, variant, line, seed)
        old = base.read(path.parent/(line+"_validation.json"))
        return dict(sha256=old["sha256"], epochs=4, cap=4, chosen=old["epoch"], parameters=old["parameters"],
                    curve=old["curve"], seconds=old["seconds"], peak_mib=old["peak_cuda_mib"],
                    history=4, masked=[], pos_weight=[v["positive_weight"] for v in old["validation"]])
    if variant in ("rate", "persist"):
        return dict(sha256=None, parameters=0, epochs=0, chosen=None, seconds=None, peak_mib=None)
    row = base.read(folder(root, variant, line, seed)/"run.json")
    base.require((row["variant"], row["product"], row["seed"]) == (variant, line, seed), "运行记录错位")
    row.update(seconds=row["curve"][-1]["seconds"], peak_mib=row["curve"][-1]["peak_mib"])
    return row


def previous(counts, t, width):
    if width not in (4, 12) or t < width:
        raise ValueError("历史窗口无效")
    return (counts[t-width:t] > 0).any(axis=0)


def labels(archive, line):
    packed = archive[base.PRODUCT_ARRAYS[line][0]]
    train = base.unpack_head(packed[:, slice(*TRAIN)])
    rates = train.mean(axis=(1, 2))
    valid = base.unpack_head(packed[:, slice(*VAL)]).astype(bool)
    return rates, valid


@torch.no_grad()
def predict(root, x, variant, line, seed, record):
    path = model_path(root, variant, line, seed)
    base.require(digest(path) == record["sha256"], "模型校验失败")
    model = Forecast(len(base.WINDOWS[line]), variant).to(DEVICE)
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    base.require(sum(p.numel() for p in model.parameters()) == record["parameters"], "参数数目不符")
    model.eval()
    predictions = []
    # Keep the #9 validation tensor layout, batch order and sigmoid placement.
    offset = 7 if variant == "hist8" else 3
    view = x[VAL[0]-offset-TRAIN[0]:].clone()
    for i in range(0, VAL[1]-VAL[0], BATCH):
        j = min(VAL[1]-VAL[0], i+BATCH)
        if offset == 3:
            batch = base.history((view, 3), i, j)
        else:
            idx = torch.arange(i, j, device=x.device)[:, None] + torch.arange(8, device=x.device)
            batch = view[idx]
        if variant in MASKS:
            batch[:, :, MASKS[variant]] = 0.
        predictions.append(model(batch)[0])
    return torch.cat(predictions).cpu().sigmoid().numpy().transpose(1, 0, 2, 3).reshape(-1, VAL[1]-VAL[0], 4615)


def by_period(y, p, threshold):
    forecast = p >= np.float32(threshold)
    stats = {}
    for k in range(len(y)):
        hour = ((VAL[0]+k) % 96)//4
        group = hour//6*6
        key = f"{group:02d}–{group+6:02d}"
        row = stats.setdefault(key, dict(n=0, positives=0, fp=0, fn=0))
        row["n"] += y[k].size
        row["positives"] += int(y[k].sum())
        row["fp"] += int((~y[k] & forecast[k]).sum())
        row["fn"] += int((y[k] & ~forecast[k]).sum())
    return stats


def score(root, x, archive, line, variant, seed, rates, ys, persistence, ref=None):
    record = records(root, variant, line, seed)
    if variant == "ref":
        old = base.read(model_path(root, variant, line, seed).parent/(line+"_validation.json"))
    if variant not in ("rate", "persist"):
        prob = predict(root, x, variant, line, seed, record)
    heads, tables = [], []
    for i, ((a, b), y) in enumerate(zip(base.WINDOWS[line], ys)):
        if variant == "persist":
            p = persistence[b-a]
        elif variant == "rate":
            p = np.full(y.shape, rates[i], np.float32)
        else:
            p = prob[i]
        table, q = scan(y, p)
        floor = ref["heads"][i]["best"] if ref else None
        best, matched, reason = points(table, floor["tp"] if floor else None)
        base.require(q["n"] == N and all(sum(t[k] for k in WATCH) == N for t in table),
                     "混淆矩阵总数错误")
        if variant == "ref":
            before = old["validation"][i]
            base.require(all(before[k] == best[k] for k in WATCH)
                         and abs(best["threshold"]-before["threshold"]) < 1e-6
                         and abs(q["brier"]-before["brier"]) < 1e-6
                         and abs(q["ece"]-before["ECE_10_bins"]) < 1e-6
                         and abs(rates[i]-before["train_positive_rate"]) < 1e-6,
                         f"#9 复算不符 {line} 头{i+1}")
        rate = float(rates[i])
        br = q["prevalence"]*(1-rate)**2 + (1-q["prevalence"])*rate**2
        q.update(head=i+1, window=[a, b], train_rate=rate, rate_brier=br,
                 bss=1-q["brier"]/br if br else None, floor=(floor or best)["POD"],
                 best=best, matched=matched, infeasible=reason,
                 period=by_period(y, p, best["threshold"]))
        tables.append([[r["tp"], r["fp"]] for r in table])
        heads.append(q)
    return dict(variant=variant, product=line, seed=seed, record=record, heads=heads,
                scan=tables, summary=dict(summarize(heads), **{k: record[k] for k in
                 ("seconds", "peak_mib", "parameters", "epochs", "chosen")}))


def verify_source():
    src = base.ROOT.parent/"02_原始数据"
    audit = base.read(base.LOCAL/"issue6_v2/source_audit.json")
    for name, row in audit["tables"].items():
        base.require(base.digest(src/name) == row["sha256"], f"源文件变化 {name}")


def score_all(root, partial=False):
    verify_source()
    x, archive, config = prepare()
    base.require(json.loads(json.dumps(config)) == base.read(root/"settings.json"), "训练环境已改变")
    with archive:
        counts = archive["lightning_count"][:VAL[1]]
        persistence = {width: np.stack([previous(counts, t, width).ravel() for t in range(*VAL)])
                       for width in (4, 12)}
        for line in base.WINDOWS:
            rates, ys = labels(archive, line)
            for seed in SEEDS:
                ref = None
                for variant in ("ref", "rate", "persist", *RUNS):
                    path = folder(root, variant, line, seed)
                    if variant in RUNS and not (path/"run.json").exists() and partial:
                        continue
                    path.mkdir(parents=True, exist_ok=True)
                    target = path/"validation.json"
                    fingerprint = [digest(HERE/f) for f in ("precision_metrics.py", "score_precision.py")]
                    rec = records(root, variant, line, seed)
                    if target.exists():
                        result = base.read(target)
                        base.require(result["record"] == rec and result["fingerprint"] == fingerprint,
                                     "评估版本已变化，不能沿用旧结果")
                        if rec["sha256"]:
                            base.require(digest(model_path(root, variant, line, seed)) == rec["sha256"], "权重损坏")
                    else:
                        result = score(root, x, archive, line, variant, seed, rates, ys, persistence, ref)
                        result["fingerprint"] = fingerprint
                        base.save(target, result)
                    if variant == "ref":
                        ref = result
                print(line, seed, "已复算可用模型", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="issue25")
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    try:
        base.require(args.run.isidentifier(), "运行名错误")
        score_all(base.LOCAL/args.run, args.partial)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        sys.exit(f"验证中止。{exc}")
