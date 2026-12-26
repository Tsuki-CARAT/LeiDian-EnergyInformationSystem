"""Export aggregate validation reports, leaving fitted models and complete scans local."""
import csv
import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from issue10_validate import (OUT, base, digest, METHODS, SPLITS, summarize, best_probability,
                              LINES, points)

NAMES = {"1h_24": "1h × 24", "3h_8": "3h × 8", "1h_3h": "1h & 3h"}
COLORS = ["#58687e", "#d97a21", "#117f74", "#7859ac"]


def tsv(path, rows):
    # End with a populated field even when a bin is empty or a check has no failure reason.
    fields = list(rows[0])
    last = {"bins.tsv": "n", "reverse.tsv": "method"}.get(path.name)
    if last:
        fields.remove(last)
        fields.append(last)
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def plot(out, data, part):
    fig, axes = plt.subplots(2, 3, figsize=(13, 6.8), height_ratios=[2, 1])
    for col, line in enumerate(NAMES):
        ax, bx = axes[:, col]
        ax.plot([0, 1], [0, 1], "--", color="#94a3b8", lw=1)
        for j, method in enumerate(METHODS):
            bins = [h[part][method]["bins"] for h in data[line]["heads"]]
            n = np.asarray([[b["n"] for b in head] for head in bins]).sum(0)
            def pooled(k):
                total = np.sum([[b["n"]*(b[k] or 0.) for b in head] for head in bins], axis=0)
                return total[n > 0]/n[n > 0]
            ax.plot(pooled("mean"), pooled("frequency"), "o-", markersize=4,
                    lw=1.4, color=COLORS[j], label=method.capitalize())
            bx.bar(np.arange(10)*.1+.02+.02*j, n, .019, color=COLORS[j])
        ax.set(title=NAMES[line], xlim=(-.01, 1.01), ylim=(-.02, 1.02))
        bx.set(xlim=(0, 1), yscale="log", ylim=(.8, 1e8), xlabel="Forecast probability")
        for a in (ax, bx):
            a.spines[["top", "right"]].set_visible(False)
            a.grid(axis="y", alpha=.2)
            a.set_axisbelow(True)
    axes[0, 0].set_ylabel("Observed frequency")
    axes[1, 0].set_ylabel("Samples per bin (log)")
    title = "Late validation with early calibration" if part == "transfer" else "Full validation (in sample)"
    fig.suptitle(title+"   /   Seed 2026, pooled heads", fontsize=15, y=.98)
    fig.legend(*axes[0, 0].get_legend_handles_labels(), loc="upper center", ncol=4,
               bbox_to_anchor=(.5, .945), frameon=False)
    fig.tight_layout(rect=(0, 0, 1, .9))
    fig.savefig(out/f"reliability_{part}.png", dpi=160)
    plt.close(fig)


def export(out):
    out.mkdir(exist_ok=True, parents=True)
    cfg = base.read(OUT/"validation_index.json")
    extra = base.read(OUT/"sensitivity.json")
    base.require(extra["source"] == digest(OUT/"validation_index.json"), "步长复验版本错误")
    data, means, heads, bins, scans, reverse, blocks, sensitivity = {}, [], [], [], [], [], [], []
    for line in LINES:
        path = OUT/f"{line}.json"
        spec = cfg["products"][line]
        base.require(digest(path) == spec["results_sha256"], "指标版本错误")
        d = data[line] = base.read(path)
        rec = best_probability(d["summary"]["transfer"])
        base.require(rec == spec["recommended"], "推荐方案复算不符")
        for part in SPLITS:
            for m in METHODS:
                summary = summarize([h[part][m] for h in d["heads"]])
                base.require(summary == d["summary"][part][m], "指标不一致")
                means.append(dict(line=line, part=part, method=m, recommended=m == rec, **summary))
                for h in d["heads"]:
                    r = h[part][m]
                    key = dict(line=line, head=h["head"], start_frame=h["window"][0],
                               end_frame=h["window"][1], part=part, method=m)
                    base.require(points(r["scan"])[0] == r["fit_best"]
                                 and r["point"]["threshold"] == r["fit_best"]["threshold"],
                                 "阈值选择错误")
                    heads.append(dict(key, train_rate=h["train_rate"], **r["point"],
                                      **{k: r[k] for k in ("n", "positives", "prevalence", "brier",
                                                          "ece", "ap", "rate_brier", "bss")}))
                    scans.extend(dict(key, **pt) for pt in r["scan"])
                    bins.extend(dict(key, bin_index=i, **b) for i, b in enumerate(r["bins"]))
                    if part == "full":
                        v = r["reverse"]
                        lo, hi = v.get("alerts", [None, None])
                        reverse.append(dict(key, origin=v.get("origin"), low=v.get("low"),
                                            high=v.get("high"), alerts_low=lo, alerts_high=hi,
                                            reason=v.get("reason")))
                    blocks.extend(dict(key, **b) for b in r.get("first_four_blocks", []))
        for row in extra["products"][line]:
            for mode in ("coarse", "fine"):
                sensitivity.append(dict(line=line, head=row["head"], method=row["method"],
                                        step=.01 if mode == "coarse" else .001, **row[mode]))
    base.require(len(heads) == 272 and len(scans) == 26928 and len(bins) == 2720, "缺少评估行")
    for name, rows in (("summary", means), ("heads", heads), ("bins", bins), ("reverse", reverse),
                       ("short_blocks", blocks), ("sensitivity", sensitivity)):
        tsv(out/f"{name}.tsv", rows)
    tsv(OUT/"scan.tsv", scans)
    for part in SPLITS:
        plot(out, data, part)
    base.save(out/"comparison.json", {line: d["comparison"] for line, d in data.items()})
    print("Exported", len(means), "groups,", len(heads), "head evaluations,", len(scans), "cuts")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT/"report")
    export(parser.parse_args().out)
