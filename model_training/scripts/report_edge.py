"""Audit both stages, export aggregate results and compare operating points."""

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from train_edge import LINES, SEEDS, PARENT, base, digest
from train_edge_joint import OUT as JOINT
from score_edge import select, verdict
from precision_metrics import metrics, points, mean_all
from report_storm import tsv, LABEL

RESIDUAL = base.LOCAL/"edge_v1"
REVIEW = base.LOCAL/"edge_review_v1"
STAGES = {"residual":RESIDUAL,"joint":JOINT,"blend":base.LOCAL/"edge_blend_v1"}


def audit(h):
    n,pos = h["n"], h["positives"]
    table = [metrics(t,f,pos-t,n-pos-f,i/100) for i,(t,f) in enumerate(h["scan"],1)]
    base.require(n==1541410 and len(table)==99 and all(min(r[k] for k in ("tp","fp","tn","fn"))>=0
                 for r in table),"计数范围错误")
    best,matched,_ = points(table,h["floor_tp"])
    strict = points(table,h["strict_tp"])[1]
    for ref,row in zip((best,matched,strict),(h["best"],h["matched"],h["strict"])):
        base.require((ref is None and row is None) or (ref is not None and row is not None and
                     all(row[k]==v for k,v in ref.items())), "阈值选择未复现")
    return table


def figures(table,curves):
    colors = ["#177B71","#C06335"]
    plt.rcParams.update({"axes.spines.top":False,"axes.spines.right":False,"font.size":10,
                         "text.color":"#18324A","axes.edgecolor":"#C4D2DA"})
    fig,ax = plt.subplots(1,3,figsize=(13,6.7),layout="constrained")
    for a,line in zip(ax,LINES):
        rows = [r for r in table if r["line"]==line and r["case"]!="parent"]
        baseline = next(r for r in table if r["line"]==line and r["case"]=="parent")
        y = np.arange(len(rows))
        for i,r in enumerate(rows):
            for j,k in enumerate(("strict_fp","exact_fp")):
                if r[k] is None:
                    a.text(0,i-.17," NA",va="center",fontsize=8)
                else:
                    v = (r[k]/baseline[k]-1)*100
                    a.barh(i-.17+j*.34,v,height=.31,color=colors[j],
                           label=["POD floor","Same hits"][j] if i==0 else None)
        a.set_yticks(y,[r["case"] for r in rows])
        a.axvline(0,color="#354F6B",lw=.9)
        for split in (12.5,15.5):
            a.axhline(split,color="#94A9BA",ls="--",lw=.9)
        a.invert_yaxis()
        a.set_title(LABEL[line])
        a.grid(axis="x",alpha=.2)
    fig.legend(*ax[0].get_legend_handles_labels(),loc="outside upper center",ncol=2,frameon=False)
    fig.supxlabel("False positives vs parent (%)    /    Stages from top: residual, end-to-end, ensemble")
    fig.savefig(REVIEW/"false_positives.png",dpi=145)
    plt.close(fig)
    fig,axes = plt.subplots(2,3,figsize=(13,7),layout="constrained")
    for a,key in zip(axes,("validation","ap")):
        for col,line in enumerate(LINES):
            for seed,ls in zip(SEEDS,("-","--")):
                for case,color in zip(("spatial","boundary","regime"),("#187A70","#B45B32","#3D5C99")):
                    rows = [r for r in curves if r["line"]==line and r["case"]==case and r["seed"]==seed]
                    x,y = [r["epoch"] for r in rows],[r[key] for r in rows]
                    a[col].plot(x,y,ls,color=color,label=f"{case} {seed}")
                    if key=="ap":
                        i = int(np.argmax(y))
                        a[col].scatter(x[i],y[i],color=color,s=18)
            if not col:
                a[col].set_ylabel("Validation loss" if key!="ap" else "Binned validation AP")
            if key=="validation":
                a[col].set_title(LABEL[line])
            a[col].grid(alpha=.15)
    fig.legend(*axes[0,0].get_legend_handles_labels(),loc="outside upper center",ncol=6,frameon=False)
    fig.supxlabel("Epoch   /   Dots show selected checkpoints")
    fig.savefig(REVIEW/"training.png",dpi=140)
    plt.close(fig)


def main():
    REVIEW.mkdir(exist_ok=True)
    runs,table,curves,heads,scans = [],[],[],[],[]
    index = dict(validation_only=True,test_evaluated=False,seed=2026,source="storm_v1",
                 parent_index=digest(PARENT/"candidate_index.json"),products={})
    for stage,root in STAGES.items():
        meta = base.read(root/"summary.json")
        base.require(meta["config"]==digest((JOINT if stage=="blend" else root)/"config.json"),"配置版本变化")
        for line in LINES:
            info = meta["products"][line]
            pairs = info["pairs"]
            base.require(info==select(pairs),"判定变化")
            index["products"].setdefault(line,{})[stage] = info["selected"]
            for case,pair in pairs.items():
                tags = dict(line=line,stage=stage,case=case)
                ref = {"residual":"point","joint":"spatial","blend":"parent"}[stage]
                comparable = all(r["matched_precision"] is not None and r["strict_fp"] is not None
                                 for r in pairs[ref])
                means = {k:mean_all([r[k] for r in pair]) for k in pair[0]}
                table.append(dict(tags,reason=info["reasons"].get(case,"对照"),
                                  vs_control=(verdict(pair,pairs[ref]) if comparable else "对照检出下限不可达")
                                  if case not in (ref,"parent") else None,
                                  **means))
                for seed,s in zip(SEEDS,pair):
                    path = root/line/str(seed)/case
                    r = base.read(root/f"{line}_{seed}_{case}.json" if stage=="blend" else path/"validation.json")
                    base.require(s==r["summary"] and (line,case,seed)==(r["line"],r["case"],r["seed"]),
                                 "记录错位")
                    tag = dict(tags,seed=seed)
                    run = dict(tag,chosen=r.get("chosen"),sha256=r.get("sha256") or ",".join(r["components"]),**s)
                    if case!="parent" and stage!="blend":
                        rec = base.read(path/"run.json")
                        base.require(rec["sha256"]==r["sha256"]==digest(path/"model.pt"),"权重摘要不符")
                        for k in ("epochs","parameters","seconds","peak_mib"):
                            run[k]=rec[k]
                        for row in rec["curve"]:
                            curves.append(dict(tag,epoch=row["epoch"],train=row["train"],
                                               validation=row["validation"],ap=row.get("ap"),seconds=row["seconds"]))
                    else:
                        run.update(epochs=None,parameters=None,seconds=None,peak_mib=None)
                    runs.append(run)
                    for h in r["heads"]:
                        ht = dict(tag,head=h["head"],begin=h["window"][0],end=h["window"][1])
                        for k in ("n","positives","floor_tp","strict_tp","ap","far20","pod90","pod88",
                                  "target","brier","ece","bss","reason","strict_reason"):
                            ht[k] = h[k]
                        rows = audit(h)
                        for mode in ("best","matched","strict","exact","transfer"):
                            pt = h[mode] or {}
                            heads.append(dict(ht,mode=mode,**{k:pt.get(k) for k in
                                              (*rows[0].keys(),"near_fp","top34_fp")}))
                        scans.extend(dict(tag,head=h["head"],cut_pct=k,tp=row["tp"],fp=row["fp"],
                                          fn=row["fn"],tn=row["tn"]) for k,row in enumerate(rows,1))
    for name,rows in (("runs",runs),("means",table),("curves",curves),("heads",heads),("scan",scans)):
        tsv(REVIEW/(name+".tsv"),rows)
    figures(table,curves)
    base.save(REVIEW/"decisions.json",index)
    print(index,len(scans),len(heads))
    for r in table:
        if r["stage"]=="joint" or r["case"] in ("parent","point","wide","edge","hard20","hard30"):
            print(r["line"],r["case"],*[None if r[k] is None else round(r[k],6) for k in
                  ("best_CSI","matched_precision","strict_fp","exact_fp","ap","transfer_CSI","n90")])


if __name__=="__main__":
    main()
