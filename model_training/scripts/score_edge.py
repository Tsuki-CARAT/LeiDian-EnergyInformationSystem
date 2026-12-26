"""Validation-only comparison of residual classifiers. No test evaluation."""
from pathlib import Path
from statistics import mean

import numpy as np
import torch
from scipy.ndimage import maximum_filter

from train_edge import (PARENT, CASES, LINES, SEEDS, BATCH, base, Decoder, prepare, features,
                        run_folder, build_data, digest)
from score_precision import labels, N
from precision_metrics import scan, points, decision, summarize, mean_all
from audit_followup import at_hits
from verify_storm import transfer

ALL = ("parent",*CASES)


def ranking(pos,neg):
    # Only positive-score boundaries can improve precision at a given recall.
    vals,counts = np.unique(pos,return_counts=True)
    tp = counts[::-1].cumsum()[::-1]
    fp = len(neg)-np.searchsorted(neg,vals)
    pod,far = tp/len(pos),fp/(tp+fp)
    at90 = fp<=9*tp
    at88 = 3*fp<=22*tp
    eligible = at88 & (5*tp>=len(pos))
    idx = np.flatnonzero(eligible)
    joint = False
    if len(idx):
        tn,fn = len(neg)-fp[idx],len(pos)-tp[idx]
        t,f = tp[idx].astype(float),fp[idx].astype(float)
        hss = 2*(t*tn-f*fn)/((t+fn)*(fn+tn)+(t+f)*(f+tn))
        joint = bool(np.any((hss>=.13)&(t/(len(pos)+f)>=.08)))
    return dict(pod90=float(pod[at90].max(initial=0)),pod88=float(pod[at88].max(initial=0)),
                far20=float(far[tp*5>=len(pos)].min()),target=joint,
                ap=float(np.dot(counts/len(pos),1-far)))


def evaluate(y,p,near,h,rate):
    table,q = scan(y,p)
    floor,strict = h["floor_tp"],h["matched"]["tp"]
    best,match,reason = points(table,floor)
    _,high,why = points(table,strict)
    pos,neg = np.sort(p[y]),np.sort(p[~y])
    cuts = np.array([t/100 for t in range(1,100)],dtype=np.float32)
    counts = np.column_stack([len(pos)-np.searchsorted(pos,cuts),len(neg)-np.searchsorted(neg,cuts)])
    base.require(q["n"]==N and np.array_equal(counts,[[r["tp"],r["fp"]] for r in table]),
                 "阈值扫描与排序法不符")
    exact = at_hits(pos,neg,strict)
    br = q["prevalence"]*(1-rate)**2+(1-q["prevalence"])*rate**2
    q.update(head=h["head"],window=h["window"],train_rate=rate,rate_brier=br,bss=1-q["brier"]/br,
             floor_tp=floor,strict_tp=strict,best=best,matched=match,strict=high,exact=exact,
             reason=reason,strict_reason=why,scan=counts.tolist(),transfer=transfer(p,y),
             **ranking(pos,neg))
    for mode in ("best","strict","exact"):
        row = q[mode]
        if row:
            false = (p>=np.float32(row["threshold"])) & ~y
            base.require(int(false.sum())==row["fp"],"误报复算不一致")
            row["near_fp"] = int((near&false).sum())
            row["top34_fp"] = int(np.sort(false.sum(1))[-34:].sum())
    return q


def aggregate(heads):
    info = summarize(heads)
    for mode in ("strict","exact","transfer"):
        obj = summarize([dict(h,matched=h[mode]) for h in heads])
        info[mode+"_feasible"] = obj["feasible"]
        for k,v in obj.items():
            if k.startswith("matched_"):
                info[mode+k[7:]] = v
    for mode in ("strict","exact","best"):
        for key in ("top34_fp","near_fp"):
            info[mode+"_"+key] = mean_all([h[mode][key] if h[mode] else None for h in heads])
    for key in ("far20","ap","pod90","pod88"):
        info[key] = mean([h[key] for h in heads])
    info.update(n90=sum(h["pod90"]>=.20 for h in heads),n88=sum(h["pod88"]>=.20 for h in heads),
                target=sum(h["target"] for h in heads))
    return info


def verdict(pair,ref):
    why = decision(pair,ref)
    if why!="达标":
        return why
    if any(r["strict_fp"] is None for r in pair):
        return "父模型检出下限不可达"
    delta = [r["strict_fp"]-s["strict_fp"] for r,s in zip(pair,ref)]
    if max(delta)>0 or sum(delta)>=0:
        return "共同下限误报未稳定下降"
    return "达标"


def select(pairs):
    reasons = {k:verdict(pair,pairs["parent"]) for k,pair in pairs.items() if k!="parent"}
    winners = [k for k,v in reasons.items() if v=="达标"]
    def rank(name):
        return tuple(sign*sum(r[k] for r in pairs[name]) for k,sign in
                     (("strict_fp",1),("matched_precision",-1),("best_CSI",-1)))
    return dict(selected=min(winners,key=rank) if winners else "parent",reasons=reasons,pairs=pairs)


@torch.no_grad()
def restore(path,case,inputs,z,rec):
    if case=="parent":
        return z,rec
    info = base.read(path/"run.json")
    base.require(info["case"]==case and info["sha256"]==digest(path/"model.pt")
                 and info["parent_sha256"]==rec["sha256"],"父模型或增量权重变化")
    net = Decoder(z.shape[1],case).to(device=z.device,memory_format=torch.channels_last).eval()
    net.load_state_dict(torch.load(path/"model.pt",map_location="cpu",weights_only=True))
    delta = torch.cat([net(features(inputs,slice(i,i+BATCH),case)) for i in range(0,len(z),BATCH)])
    if info["chosen"]==0:
        base.require(not bool(delta.any()),"零轮输出不一致")
    return z+delta,info


def assess(root,line,seed,data,cfg,ys,rates,near):
    parent = base.read(PARENT/f"{line}_{seed}_{cfg['parents'][line]}.json")
    inputs,z,rec = data
    runs = {}
    for case in ALL:
        path = root/line/str(seed)/case
        logits,record = restore(path,case,inputs,z,rec)
        p = logits.cpu().sigmoid().movedim(1,0).reshape(len(ys),-1,4615).numpy()
        if case=="parent" or record["chosen"]>0:
            heads = [evaluate(y,a,b,h,float(r)) for y,a,b,h,r in zip(ys,p,near,parent["heads"],rates)]
        else:
            heads = original
        if case=="parent":
            original = heads
            base.require(all(old["scan"]==new["scan"] for old,new in zip(parent["heads"],heads)),
                         "父模型未复现")
        s = aggregate(heads)
        runs[case] = s
        path.mkdir(exist_ok=True,parents=True)
        base.save(path/"validation.json",dict(line=line,seed=seed,case=case,summary=s,heads=heads,
                  sha256=record["sha256"],chosen=record["chosen"]))
        print(line,seed,case,record["chosen"],*(round(s[k],6) if s[k] is not None else None for k in
              ("best_CSI","matched_precision","strict_fp","exact_fp","pod90","ap")),flush=True)
    return runs


def main():
    root = run_folder()
    x,archive,prior,cfg = prepare(root)
    products = {}
    with archive:
        for line in LINES:
            rates,ys = labels(archive,line)
            near = maximum_filter(ys.reshape(len(ys),-1,65,71),size=(1,1,5,5),mode="constant").reshape(ys.shape)
            runs = [assess(root,line,seed,build_data(x,archive,prior,cfg,line,seed,True),
                           cfg,ys,rates,near) for seed in SEEDS]
            products[line] = select({case:[r[case] for r in runs] for case in ALL})
            print(line,products[line]["selected"],products[line]["reasons"],flush=True)
    base.save(root/"summary.json",dict(config=digest(root/"config.json"),
              scorer=digest(Path(__file__)),products=products,test_evaluated=False))


if __name__=="__main__":
    main()
