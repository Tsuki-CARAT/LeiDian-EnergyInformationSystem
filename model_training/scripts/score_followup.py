"""Reload the PR and new checkpoints. Export only aggregate validation statistics."""
import csv
from pathlib import Path

import numpy as np

import score_precision as sc
from precision_metrics import decision, metrics, points, scan, summarize
from train_followup import PR, CASES, VARIANTS, SEEDS, base, inputs, run_folder, folder, digest


def undo_weight(p, w):
    if not np.isfinite(w) or w <= 0:
        raise ValueError("无效正类权重")
    p = np.asarray(p, dtype=np.float64)
    return (p / (p + w * (1 - p))).astype(np.float32)


def strict_point(counts, head, floor):
    pos, n = head["positives"], head["n"]
    rows = [metrics(tp, fp, pos-tp, n-pos-fp, i/100) for i, (tp, fp) in enumerate(counts, 1)]
    return points(rows, floor)[1]


def check_pr(result, reference):
    for h in result["heads"]:
        for mode in ("matched", "best"):
            key = (result["product"], result["seed"], result["variant"], h["head"], mode)
            original = reference[key]
            point = h[mode]
            base.require(all(int(original[k]) == point[k] for k in sc.WATCH)
                         and float(original["threshold"]) == point["threshold"]
                         and abs(float(original["brier"])-h["brier"]) < 1e-7, f"PR 复算不符 {key}")


def deweight(x, line, seed, result, ys):
    prob = sc.predict(PR, x, result["variant"], line, seed, result["record"])
    for h, y, p, w in zip(result["heads"], ys, prob, result["record"]["pos_weight"]):
        _, q = scan(y, undo_weight(p, w))
        h["unweighted"] = dict(brier=q["brier"], ece=q["ece"], bss=1-q["brier"]/h["rate_brier"],
                               bins=q["bins"])
    for k in ("brier", "ece", "bss"):
        result["summary"]["corrected_"+k] = float(np.mean([h["unweighted"][k] for h in result["heads"]]))


def assess(root, x, archive, line, seed, reference):
    variant = VARIANTS[line]
    rates, ys = sc.labels(archive, line)
    ref = base.read(folder(PR, "ref", line, seed)/"validation.json")
    check_pr(ref, reference)
    results = {}
    for case in ("pr", *CASES):
        source = PR if case == "pr" else root/case
        result = sc.score(source, x, archive, line, variant, seed, rates, ys, None, ref)
        results[case] = result
        if case == "pr":
            check_pr(result, reference)
            deweight(x, line, seed, result, ys)
        strict = []
        drops = 0
        for h, old, table in zip(result["heads"], results["pr"]["heads"], result["scan"]):
            floor = old["matched"]["tp"]
            drops += int(not h["matched"] or h["matched"]["tp"] < floor)
            h["pr_floor"] = strict_point(table, h, floor)
            strict.append(dict(h, matched=h["pr_floor"]))
        result["summary"]["below_pr"] = drops
        result["strict"] = summarize(strict)
        result["case"] = case
        base.save(root/f"{line}_{seed}_{case}.json", result)
        print(line, seed, case, *(result["summary"][k] for k in
              ("matched_precision", "best_CSI", "matched_POD", "matched_fp", "below_pr")), flush=True)
    return dict(ref=ref["summary"], **{key: val["summary"] for key, val in results.items()})


def compare(runs):
    pairs = {k: [r[k] for r in runs] for k in ("ref", "pr", *CASES)}
    reasons = {case: {k: decision(pairs[case], pairs[k]) for k in ("ref", "pr")} for case in CASES}
    passed = [case for case in CASES if all(v == "达标" for v in reasons[case].values())]
    def rank(case):
        return tuple(sum(r[k] for r in pairs[case])*sign for k, sign in
                     (("matched_precision", -1), ("best_CSI", -1), ("seconds", 1)))
    return dict(reasons=reasons, candidate=min(passed, key=rank) if passed else "pr", pairs=pairs)


def main():
    root = run_folder()
    x, archive = inputs(root)
    published = base.ROOT/"results/issue25/heads.tsv"
    with published.open(encoding="utf-8-sig") as f:
        reference = {(r["line"], int(r["seed"]), r["case"], int(r["head"]), r["mode"]): r
                     for r in csv.DictReader(f, delimiter="\t")}
    report = {}
    with archive:
        for line in base.WINDOWS:
            report[line] = compare([assess(root, x, archive, line, seed, reference) for seed in SEEDS])
    base.save(root/"summary.json", dict(products=report, settings=digest(root/"settings.json"),
              published=digest(published), scorer=digest(Path(__file__)), test_evaluated=False))


if __name__ == "__main__":
    main()
