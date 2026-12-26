"""Independent scan audit and secondary validation diagnostics, never used to select."""
import csv
from pathlib import Path
import numpy as np

from train_followup import PR, CASES, VARIANTS, SEEDS, base, inputs, run_folder, digest
from score_followup import undo_weight
from score_precision import predict, labels, N
from precision_metrics import metrics, scan


def at_hits(positives, negatives, target):
    """Sorted scores. Include all ties; never use truth to break a tie."""
    if target <= 0 or target > len(positives):
        raise ValueError("目标命中数无效")
    cut = positives[-target]
    fn = int(positives.searchsorted(cut))
    tn = int(negatives.searchsorted(cut))
    return metrics(len(positives)-fn, len(negatives)-tn, fn, tn, float(cut))


def audit(y, p, counts, h, pr_hit, weight):
    pos, neg = np.sort(p[y]), np.sort(p[~y])
    cuts = np.array([t/100 for t in range(1, 100)], dtype=np.float32)
    hits = len(pos) - np.searchsorted(pos, cuts)
    misses = len(neg) - np.searchsorted(neg, cuts)
    base.require(len(pos)+len(neg) == N and np.array_equal(np.column_stack((hits, misses)), counts),
                 "排序复算与扫描表不符")
    csi = hits / (len(pos) + misses)
    best = int(csi.argmax())
    for key, floor in (("best", None), ("matched", round(h["floor"]*len(pos))), ("pr_floor", pr_hit)):
        choices = [i for i in range(99) if floor is not None and hits[i] >= floor and hits[i]+misses[i]]
        if floor is not None and not choices:
            base.require(h[key] is None, "不可达头错误")
            continue
        i = best if floor is None else min(choices, key=lambda k: (misses[k]/(hits[k]+misses[k]), -csi[k], k))
        base.require(h[key] == metrics(int(hits[i]), int(misses[i]), int(len(pos)-hits[i]),
                                       int(len(neg)-misses[i]), (i+1)/100), "阈值或指标复算不符")
    exact = at_hits(pos, neg, pr_hit)
    _, q = scan(y, undo_weight(p, weight))
    return dict(pr_tp=pr_hit, **exact, brier=q["brier"], ece=q["ece"], bss=1-q["brier"]/h["rate_brier"])


def main():
    root = run_folder()
    report = base.read(root/"summary.json")
    base.require(report["settings"] == digest(root/"settings.json"), "实验元数据变化")
    x, archive = inputs(root)
    rows = []
    with archive:
        for line, variant in VARIANTS.items():
            _, ys = labels(archive, line)
            for seed in SEEDS:
                pr = base.read(root/f"{line}_{seed}_pr.json")
                for case in ("pr", *CASES):
                    data = base.read(root/f"{line}_{seed}_{case}.json")
                    rec = data["record"]
                    prob = predict(PR if case == "pr" else root/case, x, variant, line, seed, rec)
                    for i, (y, p) in enumerate(zip(ys, prob)):
                        target = pr["heads"][i]["matched"]["tp"]
                        row = audit(y, p, data["scan"][i], data["heads"][i], target, rec["pos_weight"][i])
                        rows.append(dict(line=line, case=case, seed=seed, head=i+1, **row))
            print(line, "verified", len(rows), flush=True)
    with (root/"diagnostics.tsv").open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("Verified", len(rows)*99, "points. Excess hits from ties", sum(r["tp"]-r["pr_tp"] for r in rows))


if __name__ == "__main__":
    main()
