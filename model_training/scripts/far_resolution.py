"""Secondary .001-grid sensitivity diagnostic, separate from the primary study."""
from pathlib import Path
import numpy as np
from precision_metrics import metrics
from train_precision import TRAIN, VAL
from verify_storm import direct
from issue10_validate import make_index, observations, BLEND, replay
from score_far import (one, context, parent_prediction, view, LINES, REPORT, base, digest,
                       labels, SEEDS, copy, STAGES)
from validation_calibration import FIRST, LATER
from issue10_calibration import rank_stats
from far_metrics import equal_hits, summary

PLAN = base.ROOT/"experiments/far_reduction/resolution_plan.md"
CONFIG = {"1h_24":("joint_pool","history_rank","joint_lightning"),
          "3h_8":("oldpool","history_long","history_rank"),
          "1h_3h":("history_recent","history_long")}
CUTS = np.arange(1,1000,dtype=np.float32)/1000


def grid(p,y,floor=None):
    pos,neg = np.sort(p[y]),np.sort(p[~y])
    base.require(len(pos)>0,"选点段没有正样本")
    tp = len(pos)-np.searchsorted(pos,CUTS)
    fp = len(neg)-np.searchsorted(neg,CUTS)
    def decision(i):
        t,f = int(tp[i]),int(fp[i])
        cut = (int(i)+1)/1000
        point = metrics(t,f,len(pos)-t,len(neg)-f,cut)
        base.require(point==direct(p,y,cut),"阈值复算失败")
        return point
    best = decision(np.argmax(tp/(len(pos)+fp)))
    if floor is None:
        return best,best
    valid = np.flatnonzero(tp>=floor)
    return best,decision(valid[-1]) if valid.size else None


def compare(p,y,ref):
    floor = None if ref is None else ref["best"]["tp"]
    best,strict = grid(p,y,floor)
    cut = grid(p[:FIRST],y[:FIRST])[0]["threshold"]
    point = direct(p[LATER:],y[LATER:],cut)
    return dict(best=best,strict=strict,exact=equal_hits(p,y,best["tp"] if floor is None else floor),
                transfer=point,ap=rank_stats(p,y),brier=float(np.mean((p.astype(float)-y)**2)),
                ece=None)


def predict(ctx, archive, line, seed):
    z,sha = parent_prediction(ctx,line,seed)
    forecasts = {"parent":view(z)}
    for name in CONFIG[line]:
        if name=="oldpool":
            spec = copy.deepcopy(make_index()["products"][line])
            shas = base.read(BLEND/f"{line}_{seed}_uniform.json")["components"]
            for c,b in zip(spec["components"],shas,strict=True):
                c.update(weights=c["weights"].replace("2026",str(seed)),sha256=b)
            forecasts[name] = replay(line,spec,ctx[0][VAL[0]-TRAIN[0]-3:],observations(archive))
        elif name=="joint_pool":
            total = forecasts["parent"].astype(float)
            for case in STAGES["joint"].CASES:
                a,_ = one("joint",line,seed,case,ctx,z,sha)
                total += a
            forecasts[name] = (total/5).astype(np.float32)
        else:
            stage,case = name.split("_")
            forecasts[name] = one(stage,line,seed,case,ctx,z,sha)[0]
    a,b = CONFIG[line][:2]
    forecasts["half"] = (forecasts[a]+forecasts[b])*.5
    return forecasts


def main():
    ctx,archive = context()
    cfg = dict(plan=digest(PLAN),source=digest(REPORT/"summary.json"),test_evaluated=False,products={})
    with archive:
        for line in LINES:
            _,ys = labels(archive,line)
            rows = []
            for seed in SEEDS:
                out = {}
                old = base.read(REPORT/f"{line}_{seed}.json")
                forecasts = predict(ctx,archive,line,seed)
                for n,p in forecasts.items():
                    heads = [compare(a,y,None if n=="parent" else out["parent"][i])
                             for i,(a,y) in enumerate(zip(p,ys,strict=True))]
                    if n in old:
                        base.require(all(abs(h["brier"]-r["brier"])<1e-10 for h,r in
                                         zip(heads,old[n]["heads"],strict=True)),"重新推理不一致")
                    out[n] = heads
                    print(line,seed,n,*[round(t,6) if t is not None else None for t in
                        (summary(heads)[k] for k in ("best_CSI","best_POD","best_FAR","strict_FAR",
                         "strict_fp","transfer_CSI","transfer_POD","transfer_FAR"))],flush=True)
                del forecasts,p
                base.save(REPORT/f"fine_{line}_{seed}.json",out)
                rows.append({n:summary(h) for n,h in out.items()})
            cfg["products"][line] = rows
    base.save(REPORT/"fine.json",cfg)


if __name__=="__main__":
    main()
