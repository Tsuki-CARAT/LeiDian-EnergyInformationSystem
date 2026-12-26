"""Paired threshold evaluation with the same POD floors for all models."""
from pathlib import Path
from statistics import mean

import numpy as np
import torch

from train_storm import (base, PREV, OLD, CASES, VARIANTS, SEEDS, BATCH, VAL, TRAIN, Forecast,
                         snapshots, forward, digest, root_dir, load_data)
from train_followup import PR
from score_precision import labels, model_path, records, N
from precision_metrics import scan, points, decision, summarize
from score_followup import undo_weight
from audit_followup import at_hits

ALL = ("pr", "previous", *CASES)
MODES = ("best", "matched", "strict", "exact")


def common_floor(pr, previous):
    return max(pr["matched"]["tp"], previous["matched"]["tp"])


def load_model(root, line, seed, case, device):
    source = {"pr": PR, "previous": PREV/OLD[line]}.get(case, root/case)
    variant = VARIANTS[line]
    rec = records(source, variant, line, seed)
    path = model_path(source, variant, line, seed)
    base.require(digest(path) == rec["sha256"], "权重摘要不符")
    if case in CASES:
        base.require(rec["case"] == case and rec["bias"] == (
            "frozen_bias.npy" if case in ("prior", "joint") else None), "模型与偏置配置错位")
    model = Forecast(len(base.WINDOWS[line]), variant).to(device)
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    bias = None
    if rec.get("bias"):
        p = root/rec["bias"]
        base.require(digest(p) == base.read(root/"settings.json")["frozen_sha256"], "偏置校验失败")
        bias = torch.from_numpy(np.load(p)).to(device)
    return model.eval(), bias, rec


@torch.no_grad()
def predict(root, line, seed, case, x):
    model, bias, record = load_model(root, line, seed, case, x.device)
    indices = torch.arange(VAL[0]-TRAIN[0], VAL[1]-TRAIN[0], device=x.device)
    logits = [forward(model, snapshots(x, ids, VARIANTS[line]), bias)[0].cpu()
              for ids in indices.split(BATCH)]
    return torch.cat(logits).sigmoid().movedim(1, 0).reshape(len(base.WINDOWS[line]), -1, 4615).numpy(), record


def measure(y, p, rate, weight, floor, strict):
    table, q = scan(y, p)
    best, matched, reason = points(table, floor)
    _, high, strict_reason = points(table, strict)
    positive, negative = np.sort(p[y]), np.sort(p[~y])
    cuts = np.array([i/100 for i in range(1, 100)], dtype=np.float32)
    tp = len(positive)-np.searchsorted(positive, cuts)
    fp = len(negative)-np.searchsorted(negative, cuts)
    counts = [[r["tp"], r["fp"]] for r in table]
    base.require(q["n"] == N and np.array_equal(np.column_stack([tp, fp]), counts),
                 "排序复算未通过")
    exact = at_hits(positive, negative, strict) if strict else None
    br = q["prevalence"]*(1-rate)**2 + (1-q["prevalence"])*rate**2
    _, corrected = scan(y, undo_weight(p, weight))
    q.update(train_rate=rate, rate_brier=br, bss=1-q["brier"]/br, floor_tp=floor,
             strict_tp=strict, best=best, matched=matched, strict=high, exact=exact,
             infeasible=reason, strict_reason=strict_reason, scan=counts,
             corrected_brier=corrected["brier"], corrected_ece=corrected["ece"],
             corrected_bss=1-corrected["brier"]/br)
    return q


def summary(heads, rec):
    out = summarize(heads)
    for mode in ("strict", "exact"):
        rows = summarize([dict(h, matched=h[mode]) for h in heads])
        for k, v in rows.items():
            if k.startswith("matched_"):
                out[mode+k[7:]] = v
        out[mode+"_feasible"] = rows["feasible"]
    for k in ("corrected_brier", "corrected_ece", "corrected_bss"):
        out[k] = mean([h[k] for h in heads])
    for k in ("epochs", "chosen", "parameters", "seconds", "peak_mib", "sha256"):
        out[k] = rec[k]
    return out


def assess(root, line, seed, x, rates, ys):
    prev = [base.read(PREV/f"{line}_{seed}_{case}.json") for case in ("pr", OLD[line])]
    ref = base.read(PR/"ref"/f"{line}_{seed}"/"validation.json")
    result = {}
    for case in ALL:
        prob, rec = predict(root, line, seed, case, x)
        rows = []
        for i, (y, p) in enumerate(zip(ys, prob)):
            floor = ref["heads"][i]["best"]["tp"]
            strict = common_floor(*(r["heads"][i] for r in prev))
            row = measure(y, p, float(rates[i]), rec["pos_weight"][i], floor, strict)
            if case in ("pr", "previous"):
                old = prev[int(case=="previous")]
                base.require(old["record"]["sha256"] == rec["sha256"]
                             and old["scan"][i] == row["scan"]
                             and abs(old["heads"][i]["brier"]-row["brier"])<1e-8, "对照复算失败")
            rows.append(dict(row, head=i+1, window=base.WINDOWS[line][i]))
        result[case] = summary(rows, rec)
        base.save(root/f"{line}_{seed}_{case}.json", dict(case=case, line=line, seed=seed,
                  record=rec, summary=result[case], heads=rows))
        print(line, seed, case, *(result[case][k] for k in
              ("matched_precision", "best_CSI", "strict_fp", "strict_POD")), flush=True)
    return result


def verdict(pair, pr, previous):
    for name, ref in (("PR", pr), ("上轮", previous)):
        reason = decision(pair, ref)
        if reason != "达标":
            return name+"对照："+reason
    if any(r["strict_feasible"] != r["heads"] for r in pair):
        return "严格检出下限不可达"
    delta = [a["strict_fp"]-b["strict_fp"] for a,b in zip(pair, previous)]
    if max(delta)>0 or sum(delta)>=0:
        return "严格下限下误报未稳定减少"
    return "达标"


def select(pairs):
    reasons = {c:verdict(pairs[c], pairs["pr"], pairs["previous"]) for c in CASES}
    eligible = [c for c in CASES if reasons[c]=="达标"]
    def rank(c):
        return tuple(sign*sum(r[k] for r in pairs[c]) for k, sign in
                     (("strict_fp", 1), ("matched_precision", -1), ("best_CSI", -1)))
    return dict(reasons=reasons, selected=min(eligible, key=rank) if eligible else "previous",
                pairs=pairs)


def main():
    root = root_dir()
    x, archive, prior = load_data(root)
    del prior
    products = {}
    with archive:
        for line in VARIANTS:
            rates, ys = labels(archive, line)
            runs = [assess(root, line, seed, x, rates, ys) for seed in SEEDS]
            products[line] = select({case:[run[case] for run in runs] for case in ALL})
            print(line, products[line]["selected"], products[line]["reasons"], flush=True)
    base.save(root/"summary.json", dict(settings=digest(root/"settings.json"),
              scorer=digest(Path(__file__)), test_evaluated=False, products=products))


if __name__ == "__main__":
    main()
