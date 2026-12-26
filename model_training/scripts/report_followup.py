"""Generate review tables and figures from audited aggregate validation results."""
import csv
import shutil
from statistics import mean
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
from train_followup import VARIANTS, CASES, SEEDS, base, run_folder, digest

LABELS = {"1h_24": "1h×24", "3h_8": "3h×8", "1h_3h": "1h&3h"}
COLORS = {"pr": "#53647A", "long": "#04786B", "spread": "#B47616", "both": "#355DB3"}


def tsv(path, rows):
    with path.open("w", encoding="utf8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def chart(loaded, report, out):
    plt.rcParams.update({"font.family": ["Microsoft YaHei", "DejaVu Sans"], "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False,
                         "axes.edgecolor": "#C4CED6", "text.color": "#19324B"})
    for loss in (False, True):
        fig, axes = plt.subplots(3, 2 if loss else 4, figsize=(13.2, 8.2), layout="constrained")
        for i, line in enumerate(VARIANTS):
            winner = report[line]["candidate"]
            for j, ax in enumerate(axes[i]):
                ax.grid(axis="y", alpha=.2)
                ax.set_axisbelow(True)
                if j == 0:
                    ax.set_ylabel(LABELS[line], fontweight="bold")
                if loss:
                    if not i:
                        ax.set_title(["Training loss", "Validation loss"][j], loc="left")
                    for case in ("long", "both"):
                        for seed, ls in zip(SEEDS, ("-", "--")):
                            rec = loaded[line, case, seed]["record"]
                            values = [r[("train", "validation")[j]] for r in rec["curve"]]
                            ax.plot(range(1, len(values)+1), values, ls, color=COLORS[case],
                                    label=f"{case}  {seed}")
                            k = rec["chosen"]
                            if j:
                                ax.scatter(k, values[k-1], color=COLORS[case], s=25)
                    ax.axvline(4, color="#9CA8B7", lw=1, ls=":")
                    ax.set_xticks([1, 4, 8, 12])
                    if i == 0 and j == 0:
                        ax.legend(ncols=2, frameon=False, fontsize=9)
                else:
                    k = ("CSI", "POD", "precision", "FAR")[j]
                    mode = "matched" if j else "best"
                    if not i:
                        ax.set_title(["Max CSI", "POD", "Precision", "FAR"][j], loc="left")
                    for case in ("pr", winner):
                        heads = zip(*(loaded[line, case, seed]["heads"] for seed in SEEDS))
                        values = [mean(r[mode][k] for r in pair) for pair in heads]
                        ax.plot(range(1, len(values)+1), values, marker="o", ms=3,
                                color=COLORS[case], label="PR #27" if case=="pr" else case)
                    ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=1))
                    ax.set_xticks([[1, 6, 12, 18, 24], range(1, 9), [1, 2]][i],
                                  labels=["0-1 h", "0-3 h"] if i==2 else None)
                    if j == 0:
                        ax.legend(frameon=False, fontsize=9)
        fig.supxlabel("Epoch   /   Dots mark selected epochs" if loss else
                      "Forecast head   /   CSI and POD-constrained metrics use separate thresholds")
        fig.savefig(out/("loss.png" if loss else "horizons.png"), dpi=135)
        plt.close(fig)


def main():
    root = run_folder()
    out = root/"review"
    out.mkdir(exist_ok=True)
    report = base.read(root/"summary.json")["products"]
    with (root/"diagnostics.tsv").open(encoding="utf8") as f:
        diag = {(r["line"], r["case"], int(r["seed"]), int(r["head"])): r
                for r in csv.DictReader(f, delimiter="\t")}
    runs, heads, curves, scans, loaded = [], [], [], [], {}
    for line, variant in VARIANTS.items():
        for case in ("pr", *CASES):
            for seed in SEEDS:
                key = (line, case, seed)
                r = loaded[key] = base.read(root/f"{line}_{seed}_{case}.json")
                rec = r["record"]
                tags = dict(line=line, case=case, seed=seed, variant=variant)
                orig = loaded[line, "pr", seed]["summary"]
                summary = r["summary"]
                strict = r["strict"]
                ds = [diag[key+(h["head"],)] for h in r["heads"]]
                runs.append(dict(tags, **{k:summary[k] for k in orig if not k.startswith("corrected_")},
                                 **{"delta_"+k:summary[k]-orig[k] for k in
                                    ("matched_precision","matched_fp","matched_fn","best_CSI","brier","ece")},
                                 **{"strict_"+k:strict["matched_"+k] for k in ("precision","POD","fp","fn")},
                                 **{"equal_tp_"+k:mean(float(d[k]) for d in ds) for k in ("precision","fp")},
                                 **{"corrected_"+k:mean(float(d[k]) for d in ds) for k in ("brier","ece","bss")},
                                 sha256=rec["sha256"]))
                curves.extend(dict(tags, **v) for v in rec["curve"])
                for h, table, w in zip(r["heads"], r["scan"], rec["pos_weight"]):
                    fields = dict(tags, head=h["head"], start=h["window"][0], stop=h["window"][1],
                                  n=h["n"], pos=h["positives"], train_rate=h["train_rate"], weight=w,
                                  floor=h["floor"], brier=h["brier"], ece=h["ece"], bss=h["bss"],
                                  rate_brier=h["rate_brier"])
                    for mode in ("best", "matched", "pr_floor"):
                        heads.append(dict(fields, mode=mode, **(h[mode] or {})))
                    for cut, (tp, fp) in enumerate(table, 1):
                        scans.append(dict(tags, head=h["head"], cut_pct=cut, tp=tp, fp=fp,
                                          fn=h["positives"]-tp, tn=h["n"]-h["positives"]-fp))
    base.require(len(diag)==272 and len(scans)==26928, "扫描数不符")
    for name, data in (("runs", runs), ("heads", heads), ("curves", curves), ("scan", scans)):
        tsv(out/(name+".tsv"), data)
    for file in ("diagnostics.tsv", "summary.json", "settings.json"):
        shutil.copyfile(root/file, out/file)
    chart(loaded, report, out)
    base.save(out/"versions.json", {p.name:digest(p) for p in Path(__file__).parent.glob("*.py")})
    print(out)


if __name__ == "__main__":
    main()
