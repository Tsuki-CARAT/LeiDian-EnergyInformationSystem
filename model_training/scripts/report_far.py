"""Aggregate counts and diagnostic figures only, no frame-level outputs."""
import argparse
from pathlib import Path
from statistics import mean

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from score_far import STAGES, REPORT, LINES, SEEDS, base, digest, select
from far_metrics import summary
from far_candidates import CANDIDATES, SHORT, PHASE1
from issue10_report import tsv, NAMES


def figure(rows, path):
    fig, axes = plt.subplots(1,3,figsize=(12,3.75), layout="constrained", sharey=True)
    for ax,line in zip(axes,NAMES):
        vals = [r for r in rows if r["line"]==line and r["grid"]=="fine"]
        n = len(vals)//4
        for i,seed in enumerate(SEEDS):
            subset = [r for r in vals if r["seed"]==seed]
            a,b = [[r["strict_fp"] for r in subset if r["model"]==m] for m in ("parent","new")]
            ax.bar([j+1+i*.38-.19 for j in range(n)], [100*(1-y/x) for x,y in zip(a,b)],
                   width=.36, color=("#0c8278","#405896")[i],label=str(seed))
        ax.axhline(0, color="#222",lw=.8)
        ax.set_xticks(range(1,n+1,2 if n==24 else 1))
        ax.set_title(NAMES[line])
        ax.set_xlabel("Forecast head")
        ax.spines[["top","right"]].set_visible(False)
        ax.set_axisbelow(True)
        ax.grid(axis="y", alpha=.2)
    axes[0].set_ylabel("Fewer false positives (%)")
    axes[-1].legend(loc="best",frameon=False)
    fig.suptitle("Validation at the baseline detection floor  /  0.001 threshold grid",fontsize=14)
    fig.savefig(path,dpi=160)
    plt.close(fig)


def report(out):
    out.mkdir(exist_ok=True, parents=True)
    cfg = base.read(REPORT/"exploration.json")
    raw = base.read(REPORT/"summary.json")
    fine = base.read(REPORT/"fine.json")
    primary,detail,allruns,paired,cal,curves = [],[],[],[],[],[]
    for line in LINES:
        for i,seed in enumerate(SEEDS):
            for stage,mod in STAGES.items():
                for case in mod.CASES:
                    r = base.read(mod.OUT/line/str(seed)/case/"run.json")
                    curves.extend(dict(line=line,seed=seed,model=stage+"_"+case,chosen=r["chosen"],
                                       parameters=r["parameters"],**t) for t in r["curve"])
            if line=="1h_3h":
                for case in ("trend","polarity","both","spatial"):
                    r = base.read(SHORT/str(seed)/case/"run.json")
                    curves.extend(dict(line=line,seed=seed,model="short_"+case,chosen=r["chosen"],
                                       parameters=r["parameters"],**t) for t in r["curve"])
            for grid,records in (("main",raw["products"][line]["rows"][i]),
                                 ("fine",fine["products"][line][i])):
                for n,s in records.items():
                    allruns.append(dict(line=line,seed=seed,grid=grid,model=n,**s))
                if line=="1h_3h":
                    for n,d in base.read(SHORT/f"{seed}.json").items():
                        if n!="parent":
                            allruns.append(dict(line=line,seed=seed,grid=grid,model="short_"+n,
                                                **d[grid]["summary"]))
                old = (base.read(REPORT/f"{line}_{seed}.json")["parent"]["heads"] if grid=="main"
                       else base.read(REPORT/f"fine_{line}_{seed}.json")["parent"])
                new = base.read(REPORT/f"candidate_{line}_{seed}.json")[grid]
                for m,heads in (("parent",old),("new",new)):
                    s = summary(heads)
                    key = dict(line=line,seed=seed,grid=grid,model=m)
                    primary.append(dict(key,**s))
                    for j,(h,ref) in enumerate(zip(heads,old,strict=True)):
                        if h["strict"]:
                            base.require(h["strict"]["tp"]>=ref["best"]["tp"],"下限未达到")
                        detail.append(dict(key,head=j+1,**summary([h])))
        for grid in ("main","fine"):
            for m in ("parent","new"):
                rows = [r for r in primary if r["line"]==line and r["grid"]==grid and r["model"]==m]
                base.require(len(rows)==2,"缺随机种子")
                row = {k:mean([r[k] for r in rows]) if all(r[k]!=None for r in rows) else None
                       for k in list(rows[0])[4:]}
                paired.append(dict(line=line,grid=grid,model=m,**row))
                print(line,grid,m,*[round(row[k],6) if row[k]!=None else None for k in
                    ("best_CSI","best_FAR","best_POD","strict_FAR","strict_fp","strict_POD",
                     "exact_fp","transfer_CSI","transfer_FAR","transfer_POD")])
        path = REPORT/f"calibration_{line}.json"
        base.require(cfg["products"][line]["evaluation_sha256"]==digest(path),"校准版本变化")
        for m,data in (("parent",base.read(PHASE1/f"{line}.json")),("new",base.read(path))):
            for part,methods in data["summary"].items():
                for name,r in methods.items():
                    cal.append(dict(line=line,model=m,seed=2026,part=part,method=name,**r))
    for name,rows in (("ablation",allruns),("summary",paired),("seeds",primary),("heads",detail),
                      ("calibration",cal),("curves",curves)):
        tsv(out/f"{name}.tsv",rows)
    figure(detail,out/"false_positives.png")
    print(len(set((r["line"],r["seed"],r["model"]) for r in curves)), "training runs")
    print("seconds",sum(r["seconds"] for i,r in enumerate(curves)
                        if i+1==len(curves) or curves[i+1]["epoch"]<=r["epoch"]))


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,default=REPORT/"report")
    report(parser.parse_args().out)
