"""Paired false-alarm audit, one independent decision for each product line."""
import copy
from pathlib import Path
import numpy as np
import torch

import train_far as ft
import train_far_joint as jt
import train_far_history as ht
from train_far import base, OUT, PARENT, digest, LINES, VAL, BATCH, NTRAIN, SEEDS
from score_precision import labels
from far_metrics import evaluate, summary

REPORT = base.LOCAL/"far_review_v1"
STAGES = {"frozen":ft, "joint":jt, "history":ht}


def passes(new, parent):
    return (new["strict_fp"] is not None and new["strict_FAR"] is not None
            and new["best_CSI"] >= parent["best_CSI"]
            and new["strict_fp"] < parent["best_fp"]
            and new["strict_FAR"] < parent["best_FAR"])


def stable(new, parent):
    return (new["transfer_FAR"] is not None and new["transfer_FAR"] <= parent["transfer_FAR"]
            and new["transfer_CSI"] >= parent["transfer_CSI"]
            and new["transfer_POD"] >= parent["transfer_POD"])


def select(rows):
    def avg(name, k):
        vals = [r[name][k] for r in rows]
        return sum(vals)/len(vals) if None not in vals else None
    full = [n for n in rows[0] if n!="parent" and all(passes(r[n], r["parent"]) for r in rows)]
    key = lambda name: (avg(name,"strict_fp"), -avg(name,"best_CSI"))
    full.sort(key=key)
    safe = [n for n in full if all(stable(r[n],r["parent"]) for r in rows)]
    return dict(full=full, safe=safe, choice=safe[0] if safe else "parent")


def view(z):
    return z.cpu().sigmoid().numpy().transpose(1,0,2,3).reshape(z.size(1),-1,4615)


def record(module, line, seed, case):
    dest = module.OUT/line/str(seed)/case
    rec = base.read(dest/"run.json")
    base.require((line,seed,case)==(rec["line"],rec["seed"],rec["case"]) and
                 rec["sha256"] == digest(dest/"model.pt"), "模型版本错误")
    return dest/"model.pt", rec


@torch.no_grad()
def one(stage, line, seed, case, ctx, z, sha):
    x, cfg, fields, prior, features = ctx
    path, r = record(STAGES[stage],line,seed,case)
    if stage == "joint":
        net = jt.FullForecast(line)
    else:
        base.require(sha==r["parent"],"冻结主干权重变化")
        net = ft.Correction(z.size(1)) if stage=="frozen" else ht.Adjust(z.size(1),case=="recent")
    net.load_state_dict(torch.load(path,map_location="cpu",weights_only=True))
    net.cuda().eval()
    if stage == "joint":
        ids = torch.arange(NTRAIN,NTRAIN+len(z),device=x.device)
        pred = torch.cat([jt.batch(net,case,x,fields,prior,i)[0] for i in ids.split(BATCH)])
    elif stage == "history":
        pred = net(features, z)
    else:
        net.to(memory_format=torch.channels_last)
        pred = torch.cat([net(a,b) for a,b in zip(fields[case=="coarse"][NTRAIN:].split(BATCH),
                                                  z.split(BATCH),strict=True)])
    return view(pred), r


def context():
    x, archive, cfg, fields, _, prior = ft.prepare()
    ids = torch.arange(*VAL,device=x.device)
    counts = torch.as_tensor(archive["lightning_count"][:VAL[1]],device=x.device)
    features = ht.features(counts,ids)
    return (x,cfg,fields,prior,features), archive


def parent_prediction(ctx, line, seed):
    x,cfg = ctx[:2]
    z, rec = ft.logits(x,line,seed,cfg["parent"][line],VAL)
    return z,rec["sha256"]


def assess(ctx, line, seed, ys):
    z,sha = parent_prediction(ctx,line,seed)
    p = view(z)
    old = base.read(PARENT/f"{line}_{seed}_{ctx[1]['parent'][line]}.json")
    ref = [evaluate(a,y) for a,y in zip(p,ys,strict=True)]
    base.require(sha==old["record"]["sha256"] and
                 all(r["best"]==h["best"] for r,h in zip(ref,old["heads"],strict=True)), "基准不符")
    result = dict(parent=dict(components=[sha],heads=ref,summary=summary(ref)))
    def add(name, prob, weights):
        if np.array_equal(p,prob):
            heads = ref
        else:
            heads = [evaluate(a,y,r) for a,y,r in zip(prob,ys,ref,strict=True)]
        s = summary(heads)
        result[name] = dict(components=weights,heads=heads,summary=s)
        print(line,seed,name,*(round(s[k],6) if s[k]!=None else None for k in
              ("best_CSI","best_FAR","strict_FAR","strict_fp","exact_fp","transfer_FAR")),flush=True)
    for stage,module in STAGES.items():
        group = [sha]
        total = p.astype(float)
        for case in module.CASES:
            prob,r = one(stage,line,seed,case,ctx,z,sha)
            group.append(r["sha256"])
            total += prob
            add(stage+"_"+case,prob,group[-1:] if stage=="joint" else [sha,group[-1]])
        if stage != "history":
            add(stage+"_pool",(total/len(group)).astype(np.float32),group)
    base.save(REPORT/f"{line}_{seed}.json",result)
    return {k:v["summary"] for k,v in result.items()}


def main():
    REPORT.mkdir(exist_ok=True)
    ctx, archive = context()
    data = dict(test_evaluated=False, validation=list(VAL), scorer=digest(Path(__file__)),
                metrics=digest(Path(__file__).with_name("far_metrics.py")), products={})
    for module in STAGES.values():
        cfg = base.read(module.OUT/"config.json")
        base.require(cfg["trainer"]==digest(Path(module.__file__)) and cfg["plan"]==digest(module.PLAN),
                     "训练配置变化")
    with archive:
        for line in LINES:
            _, ys = labels(archive,line)
            rows = [assess(ctx,line,seed,ys) for seed in SEEDS]
            print(line, select(rows),flush=True)
            data["products"][line]=dict(rows=rows,**select(rows))
    base.save(REPORT/"summary.json",data)


if __name__=="__main__":
    main()
