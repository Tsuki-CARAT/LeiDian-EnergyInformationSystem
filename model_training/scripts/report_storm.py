"""Build aggregate tables and plots for the storm experiments. No raw forecasts."""
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from score_storm import ALL, MODES, select
from train_storm import base, root_dir, SEEDS, VARIANTS, digest, CASES, PLAN
from precision_metrics import metrics, points, mean_all, RATES

LABEL = {"1h_24": "1h×24", "3h_8": "3h×8", "1h_3h": "1h&3h"}
COLORS = ["#808E9C", "#2D456A", "#B55A2D", "#15796E", "#664BA1"]


def tsv(path, rows):
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def review_head(h):
    n, pos = h["n"], h["positives"]
    rows = [metrics(t, f, pos-t, n-pos-f, i/100) for i, (t, f) in enumerate(h["scan"], 1)]
    best, matched, _ = points(rows, h["floor_tp"])
    strict = points(rows, h["strict_tp"])[1]
    base.require(n==1541410 and len(rows)==99 and (best, matched, strict) ==
                 (h["best"], h["matched"], h["strict"]), "逐头决策不符")
    return rows


def plot(out, data):
    plt.rcParams.update({"axes.spines.top":False, "axes.spines.right":False,
                         "font.size":10, "axes.edgecolor":"#B8C5CE", "text.color":"#1C364C"})
    for curves in (True, False):
        fig, axes = plt.subplots(3, 2 if curves else 3, figsize=(13, 8), layout="constrained")
        for i, line in enumerate(VARIANTS):
            for j, ax in enumerate(axes[i]):
                ax.grid(axis="y", alpha=.18)
                if not j:
                    ax.set_ylabel(LABEL[line], fontweight="bold")
                for c, color in zip(ALL, COLORS):
                    runs = [data[line, c, seed] for seed in SEEDS]
                    if curves:
                        if c not in CASES:
                            continue
                        key = ("train", "validation")[j]
                        ax.set_title(key.capitalize()+" loss" if not i else "")
                        for r, style in zip(runs, ("-", "--")):
                            rec = r["record"]
                            vals = [v[key] for v in rec["curve"]]
                            ax.plot(range(1, 1+len(vals)), vals, style, color=color, label=c+" "+str(r["seed"]))
                            if j:
                                k = rec["chosen"]
                                ax.scatter(k, vals[k-1], color=color, s=24)
                        ax.set_xticks([1, 4, 8, 12])
                    else:
                        mode, key, scale = [("best","CSI",100), ("matched","precision",100),
                                            ("strict","fp",.001)][j]
                        if not i:
                            ax.set_title(["Max CSI (%)","Precision at #9 POD floor (%)",
                                          "False positives at stricter floor (k)"][j])
                        vals = [mean_all([h[mode][key]*scale if h[mode] else None for h in pair])
                                for pair in zip(*(r["heads"] for r in runs))]
                        ax.plot(range(1, len(vals)+1), vals, "o-", ms=3, color=color, label=c)
                        ax.set_xticks([[1,6,12,18,24],range(1,9),[1,2]][i],
                                      labels=["0-1 h","0-3 h"] if i==2 else None)
        fig.legend(*axes[0,0].get_legend_handles_labels(), loc="outside upper center",
                   ncol=6, frameon=False)
        fig.supxlabel("Epoch   /   Dots mark lowest validation loss" if curves else
                      "Forecast head   /   Mean of seeds 2026 and 2027")
        fig.savefig(out/("loss.png" if curves else "horizons.png"), dpi=135)
        plt.close(fig)


def main():
    root = root_dir()
    report = base.read(root/"summary.json")
    settings = base.read(root/"settings.json")
    base.require(report["settings"]==digest(root/"settings.json") and settings["storm_plan"]==digest(PLAN)
                 and report["scorer"]==digest(Path(__file__).with_name("score_storm.py")), "版本不符")
    runs, heads, scans, curves, data, table = [], [], [], [], {}, []
    for line in VARIANTS:
        result = report["products"][line]
        base.require(select(result["pairs"]) == result, "筛选不符")
        for case in ALL:
            for i, seed in enumerate(SEEDS):
                r = data[line, case, seed] = base.read(root/f"{line}_{seed}_{case}.json")
                tags = dict(line=line, case=case, seed=seed, variant=VARIANTS[line])
                s = r["summary"]
                base.require(s==result["pairs"][case][i] and r["seed"]==seed and r["case"]==case,
                             "汇总表与运行不一致")
                runs.append(dict(tags, **s))
                curves.extend(dict(tags, **v) for v in r["record"]["curve"])
                for h,w in zip(r["heads"], r["record"]["pos_weight"]):
                    rows = review_head(h)
                    keys = dict(tags, head=h["head"], begin=h["window"][0], end=h["window"][1])
                    scans.extend(dict(keys, **row) for row in rows)
                    for mode in MODES:
                        pt = h[mode] or dict.fromkeys(RATES)
                        heads.append(dict(keys, mode=mode, n=h["n"], pos=h["positives"], rate=h["train_rate"],
                                          weight=w, floor=h["floor_tp"], strict_floor=h["strict_tp"],
                                          brier=h["brier"], ece=h["ece"], bss=h["bss"],
                                          corrected_brier=h["corrected_brier"], corrected_ece=h["corrected_ece"],
                                          corrected_bss=h["corrected_bss"], **pt))
            pair = result["pairs"][case]
            fields = {k:mean_all([r[k] for r in pair]) for k in pair[0] if k!="sha256"}
            table.append(dict(line=line, case=case, selected=case==result["selected"],
                              result=result["reasons"].get(case, "对照"), **fields))
            print(line, case, result["reasons"].get(case, "-"), *(f"{fields[k]:.7g}" if fields[k] is not None
                  else "NA" for k in ("best_CSI","matched_precision","matched_POD","matched_fp",
                  "strict_precision","strict_fp","strict_fn","exact_fp","brier","ece","corrected_bss")))
    base.require(len(scans)==33660 and len(heads)==1360, "未覆盖全部预测头")
    for name, rows in (("runs", runs), ("heads", heads), ("scan", scans), ("means", table),
                       ("curves", [{k:r[k] for k in ("line","case","seed","epoch","train","validation",
                                                     "seconds","peak_mib","updates")} for r in curves])):
        tsv(root/(name+".tsv"), rows)
    plot(root, data)


if __name__ == "__main__":
    main()
