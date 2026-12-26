"""Issue #10, phase one. No test split argument or test evaluation path."""
import argparse
import copy
import platform
from pathlib import Path

import numpy as np
import scipy
import sklearn
import torch

from train_edge import PARENT, observed
from train_precision import base, TRAIN, VAL, digest, MASKS
from score_precision import labels
from verify_edge import BLEND, replay, make_index
from verify_storm import manifest, direct, transfer
from precision_metrics import points, scan, SEEDS
from issue10_calibration import (assess, apply, best_probability, summarize,
                                 METHODS, FIRST, LATER, quality, rank_stats)

OUT = base.LOCAL / "issue10_val_v1"
PLAN = base.ROOT / "experiments/issue10/plan.md"
ORIGINAL = base.ROOT / "results/issue25/selected_models.json"
LINES = ("1h_3h", "3h_8", "1h_24")
SPLITS = ("full", "transfer")


def accept_blend(pairs):
    return len(pairs) == 2 and all(b["CSI"] > a["CSI"] and
        b["late_POD"] >= a["late_POD"] and b["late_CSI"] >= a["late_CSI"]
        for a, b in pairs)


def inputs(index):
    features, archive, source = base.load_inputs(base.LOCAL/"issue6_v2")
    base.require(index["source"] == source, "特征或标签版本变化")
    vals = features[VAL[0]-3:VAL[1]].copy()
    np.log1p(vals[..., :8], out=vals[..., :8])
    stats = index["normalization"]
    x = torch.from_numpy(vals).cuda() - torch.tensor(stats["mean"], device="cuda")
    x = (x / torch.tensor(stats["std"], device="cuda")).permute(0, 3, 1, 2).contiguous()
    torch.backends.cudnn.deterministic = True
    return x, archive


def observations(archive):
    counts = torch.as_tensor(archive["lightning_count"][:VAL[1]], device="cuda", dtype=torch.float32)
    return torch.cat([observed(counts, b) for b in torch.arange(*VAL, device="cuda").split(64)])


def verify_raw(prob, ys, ref, key="best", late=False):
    rows = []
    for p, y, h in zip(prob, ys, ref, strict=True):
        table, q = scan(y, p)
        point = points(table)[0]
        base.require(all(h[key][k] == v for k, v in point.items()), "原始验证决策不一致")
        if "brier" in h:
            base.require(abs(q["brier"]-h["brier"]) < 1e-9, "原始 Brier 变化")
        row = dict(CSI=point["CSI"], POD=point["POD"], FAR=point["FAR"], brier=q["brier"])
        if late:
            follow = transfer(p, y)
            base.require(follow == h["transfer"], "时段复验不一致")
            row.update({"late_"+k: follow[k] for k in ("CSI", "POD", "FAR", "fp", "fn")})
        rows.append(row)
    return {k: sum(r[k] for r in rows)/len(rows) for k in rows[0]}


def compare_three_hour(item, x, obs, ys):
    pairs = []
    for seed in SEEDS:
        pair = []
        for choice in ("parent", "uniform"):
            ref = base.read(BLEND/f"3h_8_{seed}_{choice}.json")
            spec = copy.deepcopy(item)
            if choice == "parent":
                spec["components"] = spec["components"][:1]
            for c, sha in zip(spec["components"], ref["components"], strict=True):
                if seed == 2027:
                    c.update(weights=c["weights"].replace("2026", "2027"), sha256=sha)
                base.require(c["sha256"] == sha, "融合组件不一致")
            p = replay("3h_8", spec, x, obs)
            pair.append(dict(seed=seed, choice=choice, **verify_raw(p, ys, ref["heads"], late=True)))
        pairs.append(pair)
    return pairs


def select_model(line, old, candidate, x, archive, ys):
    baseline = old["products"][line]
    base.require(baseline["seed"] == 2026 and baseline["history"] == 4, "原始版本错误")
    check = copy.deepcopy(candidate)
    check.update(variant=baseline["variant"], mask_indices=baseline["mask_indices"])
    check["components"] = [dict(type="Forecast", weights=baseline["weights"],
                               sha256=baseline["sha256"], bias=None, bias_sha256=None)]
    before = verify_raw(replay(line, check, x, None), ys, baseline["validation_only"], "max_csi")
    spec = copy.deepcopy(candidate)
    obs, comparison = None, []
    if line == "3h_8":
        obs = observations(archive)
        comparison = compare_three_hour(spec, x, obs, ys)
        if not accept_blend(comparison):
            spec.update(choice="parent", components=spec["components"][:1], extra_input=None)
    prob = replay(line, spec, x, obs)
    ref = base.read(BLEND/f"{line}_2026_{spec['choice']}.json")
    after = verify_raw(prob, ys, ref["heads"])
    spec.pop("heads")
    return prob, spec, dict(issue25=before, selected=after, paired=comparison)


def config():
    old = base.read(ORIGINAL)
    storm = manifest(PARENT)
    base.require(storm == base.read(PARENT/"candidate_index.json"), "上轮索引变化")
    edge = make_index()
    for k in ("source", "normalization"):
        base.require(old[k] == storm[k] == edge[k], "数据或预处理版本不匹配")
    base.require(old["validation"] == list(VAL) == [2006, 2340] and
                 old["train"] == list(TRAIN) and LATER-FIRST >= 95, "起报范围错误")
    for line, item in edge["products"].items():
        base.require(item["mask_indices"] == MASKS.get(item["variant"], []), "特征掩码错误")
    common = {k: edge[k] for k in ("source", "normalization", "transform", "history", "seed")}
    cfg = dict(common, validation_only=True, test_evaluated=False, train=TRAIN, validation=VAL,
               fit_early=[VAL[0], VAL[0]+FIRST], late=[VAL[0]+LATER, VAL[1]],
               threshold="float32 >= k/100, k=1..99, max CSI then lower",
               formula="sigmoid(a*logit(clip(p,1e-10,1-1e-10))+b); isotonic=np.interp",
               versions=dict(python=platform.python_version(), numpy=np.__version__, scipy=scipy.__version__,
                             sklearn=sklearn.__version__, torch=torch.__version__, cuda=torch.version.cuda),
               hashes={str(p.relative_to(base.ROOT).as_posix()): digest(p) for p in
                       (PLAN, ORIGINAL, PARENT/"candidate_index.json", Path(__file__).resolve(),
                        Path(__file__).resolve().with_name("issue10_calibration.py"))}, products={})
    return old, edge, cfg


def run():
    old, edge, cfg = config()
    x, archive = inputs(cfg)
    OUT.mkdir(exist_ok=True)
    with archive:
        for line in LINES:
            rates, ys = labels(archive, line)
            prob, spec, raw = select_model(line, old, edge["products"][line], x, archive, ys)
            print(line, raw, flush=True)
            heads = []
            for i, (p, y, rate, window) in enumerate(zip(prob, ys, rates, base.WINDOWS[line], strict=True), 1):
                scores = assess(p, y, float(rate), line == "1h_3h", "cuda")
                heads.append(dict(head=i, window=window, train_rate=float(rate), **scores))
                print(line, i, flush=True)
            summary = {s: {m: summarize([h[s][m] for h in heads]) for m in METHODS} for s in SPLITS}
            path = OUT/f"{line}.json"
            base.save(path, dict(comparison=raw, heads=heads, summary=summary))
            method = best_probability(summary["transfer"])
            spec.update(recommended=method, results_sha256=digest(path), heads=[
                dict(head=h["head"], window=h["window"], methods={
                    m: dict(params=r["params"], threshold=r["point"]["threshold"])
                    for m, r in h["full"].items()}) for h in heads])
            cfg["products"][line] = spec
            print(line, method, summary["transfer"][method], flush=True)
    base.save(OUT/"validation_index.json", cfg)


def verify():
    cfg = base.read(OUT/"validation_index.json")
    expected = config()[2]
    base.require(cfg["hashes"] == expected["hashes"] and cfg["validation_only"]
                 and not cfg["test_evaluated"], "验证版本变化")
    x, archive = inputs(cfg)
    n = 0
    with archive:
        for line in LINES:
            path = OUT/f"{line}.json"
            spec = cfg["products"][line]
            base.require(digest(path) == spec["results_sha256"], "文件校验失败")
            data = base.read(path)
            obs = observations(archive) if spec["extra_input"] else None
            predictions = replay(line, spec, x, obs)
            _, ys = labels(archive, line)
            for p, y, h, res, window in zip(predictions, ys, spec["heads"], data["heads"],
                                            base.WINDOWS[line], strict=True):
                base.require(h["window"] == res["window"] == list(window), "头窗口不一致")
                for m in METHODS:
                    for part in SPLITS:
                        row = res[part][m]
                        param = h["methods"][m] if part == "full" else row
                        q = apply(p, m, param["params"])
                        stop = len(y) if part == "full" else FIRST
                        start = 0 if part == "full" else LATER
                        rank_stats(q[:stop], y[:stop], row["scan"])
                        cut = points(row["scan"])[0]["threshold"]
                        base.require(cut == param.get("threshold", row["point"]["threshold"])
                                     and direct(q[start:], y[start:], cut) == row["point"],
                                     "参数重载后决策不一致")
                        stats = quality(q[start:], y[start:])
                        base.require(stats["bins"] == row["bins"] and stats["brier"] == row["brier"]
                                     and stats["ece"] == row["ece"], "概率复核失败")
                        n += 1
            print(line, "verified", flush=True)
    base.require(n == 272, "34 头验证不完整")
    print("Verified", n, "decisions and", n*99, "scan rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true")
    verify() if parser.parse_args().verify else run()
