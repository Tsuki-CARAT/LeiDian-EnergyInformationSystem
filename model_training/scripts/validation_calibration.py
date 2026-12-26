"""Issue 10 validation rehearsal only. No test split, no final handoff."""
from pathlib import Path
from statistics import median

import numpy as np
import torch
import scipy
from scipy.optimize import minimize
from scipy.special import expit

from train_storm import base, digest, load_data, SEEDS, VAL, VARIANTS
from score_storm import predict
from score_precision import labels
from precision_metrics import scan, points
from verify_storm import direct

ROOT = base.LOCAL/"storm_v1"
OUT = base.LOCAL/"calibration_validation_v1"
PLAN = base.ROOT/"experiments/validation_motion/plan.md"
METHODS = ("raw","inverse","temperature","platt")
FIRST, LATER = 120, 215


def logits(p):
    x = np.clip(np.asarray(p, dtype=np.float64),1e-10,1-1e-10)
    return np.log(x)-np.log1p(-x)


def calibrate(p, params):
    a,b = params
    if a==1 and b==0:
        return p
    return expit(a*logits(p)+b).astype(np.float32)


def fit(p, y, weight, device="cpu"):
    if not np.isfinite(weight) or weight<=0 or p.shape!=y.shape or y.min()==y.max():
        raise ValueError("校准输入无效或缺少一个类别")
    z = torch.as_tensor(logits(p), device=device)
    truth = torch.as_tensor(y,device=device,dtype=torch.float64)
    params = dict(raw=[1.,0.],inverse=[1.,float(-np.log(weight))])
    def value(theta):
        v = theta[0]*z+(theta[1] if len(theta)>1 else 0.)
        cost = torch.nn.functional.binary_cross_entropy_with_logits(v,truth)
        error = v.sigmoid()-truth
        results = torch.stack([cost,(error*z).mean(),error.mean()]).cpu().numpy()
        return results[0],results[1:1+len(theta)]
    for name,init,limits in (("temperature",[1.],[(.01,20.)]),
                             ("platt",[1.,0.],[(.01,20.),(-30.,30.)])):
        model = minimize(value,init,jac=True,method="L-BFGS-B",bounds=limits,
                         options={"ftol":1e-13,"gtol":1e-9,"maxiter":120,"maxls":40})
        if not model.success:
            raise ValueError(f"{name} 未收敛 {model.message}")
        params[name] = [float(model.x[0]), 0. if len(init)==1 else float(model.x[1])]
    return params


def quality(p,y):
    # No threshold search on the transfer block.
    bins = np.searchsorted(np.arange(1,10,dtype=np.float32)/10,p.ravel(),side="right")
    n = np.bincount(bins,minlength=10)
    ps = np.bincount(bins,weights=p.ravel(),minlength=10)
    hits = np.bincount(bins[y.ravel()],minlength=10)
    return dict(n=y.size,positives=int(y.sum()),prevalence=float(y.mean()),
                brier=float(np.mean((p.astype(np.float64)-y)**2)),
                ece=float(abs(ps-hits).sum()/y.size),
                bins=[dict(n=int(a),mean=float(b/a) if a else None,
                           frequency=float(c/a) if a else None) for a,b,c in zip(n,ps,hits)])


def reverse_check(prob):
    frame = prob[0].ravel()
    lo,hi = np.quantile(frame,[.1,.9]).astype(np.float32)
    if lo==hi:
        lo,hi = frame.min(),frame.max()
    counts = [int((frame>=t).sum()) for t in (lo,hi)]
    base.require(lo<hi and counts[0]>counts[1], "首帧概率无法跨阈值验证")
    return dict(origin=VAL[0],low=float(lo),high=float(hi),alerts=counts)


def best_cut(y,p):
    return points(scan(y,p)[0])[0]["threshold"]


def analyze(p, y, w, short, device):
    params = fit(p,y,w,device)
    early = fit(p[:FIRST],y[:FIRST],w,device)
    full,transfer = {},{}
    for method in METHODS:
        q = calibrate(p,params[method])
        table,stats = scan(y,q)
        best = points(table)[0]
        base.require(direct(q,y,best["threshold"])==best,"阈值复算失败")
        full[method] = dict(stats,params=params[method],point=best,check=reverse_check(q),
                            counts=[[r["tp"],r["fp"]] for r in table])
        q = calibrate(p,early[method])
        cut = best_cut(y[:FIRST],q[:FIRST])
        late = q[LATER:]
        transfer[method] = dict(quality(late,y[LATER:]),params=early[method],
                                point=direct(late,y[LATER:],cut))
    if short:
        cuts = [best_cut(y[i:i+30],p[i:i+30]) for i in range(0,FIRST,30)]
        transfer["block_median"] = dict(transfer["raw"],cuts=cuts,
                                        point=direct(p[LATER:],y[LATER:],median(cuts)))
    return dict(full=full,transfer=transfer)


def main():
    OUT.mkdir(exist_ok=True)
    x, archive, prior = load_data(ROOT)
    del prior
    parent = base.read(ROOT/"summary.json")["products"]
    cfg = dict(scorer=digest(Path(__file__)),plan=digest(PLAN),source=digest(ROOT/"settings.json"),
               parent=digest(ROOT/"candidate_index.json"),test_evaluated=False,scipy=scipy.__version__,
               validation=VAL,fit_early=[VAL[0],VAL[0]+FIRST],late=[VAL[0]+LATER,VAL[1]],
               model_seed=2026,repeat_seed=2027,formula="sigmoid(a*logit(p)+b)",
               clip=1e-10,cut_percent=list(range(1,100)),ties="lower",products={})
    with archive:
        for line in VARIANTS:
            case = parent[line]["selected"]
            rates,ys = labels(archive,line)
            cfg["products"][line] = {}
            for seed in SEEDS:
                prob,rec = predict(ROOT,line,seed,case,x)
                ref = base.read(ROOT/f"{line}_{seed}_{case}.json")
                heads = []
                for i,(p,y,w) in enumerate(zip(prob,ys,rec["pos_weight"])):
                    row = analyze(p,y,w,line=="1h_3h",x.device)
                    base.require(row["full"]["raw"]["point"]==ref["heads"][i]["best"],
                                 "验证对照与上轮不符")
                    heads.append(dict(row,head=i+1,window=base.WINDOWS[line][i],
                                      weight=w,train_rate=float(rates[i])))
                path = OUT/f"{line}_{seed}.json"
                base.save(path,dict(case=case,line=line,seed=seed,sha256=rec["sha256"],heads=heads))
                cfg["products"][line][str(seed)] = digest(path)
                print(line,seed,"verified",len(heads),flush=True)
    base.save(OUT/"config.json",cfg)


if __name__=="__main__":
    main()
