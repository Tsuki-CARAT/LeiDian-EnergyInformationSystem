"""Summarize validation diagnostics without loading forecasts or fitting a model."""
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from report_storm import tsv, LABEL
from precision_metrics import metrics, mean_all, points
from validation_calibration import base, digest, OUT, SEEDS, METHODS, VARIANTS

COLORS = ["#586779","#BC6927","#2B68AA","#10836B"]


def draw(paths, part):
    fig, axes = plt.subplots(2,3,figsize=(13,6.2),layout="constrained",
                             gridspec_kw={"height_ratios":[3,1]})
    for i,line in enumerate(VARIANTS):
        ax,counts = axes[:,i]
        ax.set_title(LABEL[line])
        ax.plot([0,1],[0,1],"--",color="#A4B4BF")
        for method,color in zip(METHODS,COLORS):
            data = paths[part,line,method]
            xx,yy,nn = [],[],[]
            for bins in zip(*(r["bins"] for r in data)):
                n = sum(b["n"] for b in bins)
                if not n:
                    continue
                xx.append(sum((b["mean"] or 0)*b["n"] for b in bins)/n)
                yy.append(sum((b["frequency"] or 0)*b["n"] for b in bins)/n)
                nn.append(n)
            ax.plot(xx,yy,"o-",ms=4,label=method,color=color)
            counts.plot(xx,nn,"o-",ms=3,color=color)
        ax.set(xlim=(-.02,1.02),ylim=(-.02,1.02))
        counts.set(xlim=(-.02,1.02),yscale="log")
        for a in (ax,counts):
            a.grid(alpha=.2)
        if i==0:
            ax.set_ylabel("Observed frequency")
            counts.set_ylabel("Bin count")
    fig.legend(*axes[0,0].get_legend_handles_labels(),loc="outside upper center",frameon=False,ncol=4)
    fig.supxlabel("Mean forecast probability   /   Pooled heads and seeds, 10 equal-width bins")
    fig.savefig(OUT/f"reliability_{part}.png",dpi=130)
    plt.close(fig)


def main():
    cfg = base.read(OUT/"config.json")
    heads, bins, scans, groups, averages = [], [], [], {}, []
    for line in VARIANTS:
        for seed in SEEDS:
            file = OUT/f"{line}_{seed}.json"
            base.require(digest(file)==cfg["products"][line][str(seed)],"校准文件变化")
            for h in base.read(file)["heads"]:
                for part in ("full","transfer"):
                    for method,r in h[part].items():
                        key = dict(line=line,seed=seed,head=h["head"],part=part,method=method)
                        n,pos = r["n"],r["positives"]
                        base.require(n==sum(b["n"] for b in r["bins"]) and
                                     n==sum(r["point"][k] for k in ("tp","fp","tn","fn")), "计数不符")
                        if part=="full":
                            table = [metrics(t,f,pos-t,n-pos-f,k/100) for k,(t,f) in enumerate(r["counts"],1)]
                            base.require(points(table)[0]==r["point"],"最大 CSI 不符")
                            scans.extend(dict(key,**point) for point in table)
                        groups.setdefault((part,line,method),[]).append(r)
                        heads.append(dict(key,n=n,positive=pos,train_rate=h["train_rate"],
                                          a=r["params"][0],b=r["params"][1],brier=r["brier"],
                                          ece=r["ece"],**r["point"]))
                        bins.extend(dict(key,bin_index=i,**b) for i,b in enumerate(r["bins"]))
    for (part,line,method),rows in groups.items():
        avg = {k:mean_all([r[k] if k in r else r["point"][k] for r in rows])
               for k in ("prevalence","brier","ece","CSI","precision","POD","FAR","HSS","fp","fn")}
        averages.append(dict(part=part,line=line,method=method,**avg))
        print(part,line,method,*[round(avg[k],7) if avg[k]!=None else None
                                  for k in ("brier","ece","CSI","POD","fp","fn")])
    for name,rows in (("heads",heads),("bins",bins),("scan",scans),("means",averages)):
        tsv(OUT/(name+".tsv"),rows)
    for part in ("full","transfer"):
        draw(groups,part)
    for seed in SEEDS:
        for method in ("raw","block_median"):
            rs = [r for r in heads if r["line"]=="1h_3h" and r["seed"]==seed and
                  r["part"]=="transfer" and r["method"]==method]
            print(seed,method,[(r["head"],r["threshold"],r["fp"],r["fn"],r["CSI"]) for r in rs])


if __name__=="__main__":
    main()
