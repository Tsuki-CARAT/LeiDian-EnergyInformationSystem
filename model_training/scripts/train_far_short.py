"""A zero-intercept correction for the two nowcast heads only."""
import time
from pathlib import Path

import torch
from torch.nn import functional as F

from train_far import (prepare, get_line, TRAIN, VAL, NTRAIN, SEEDS, base, digest, logits, approx_ap,
                       stopping, batch_order, spatial_cost, OUT as PREV)
from score_far import view
from far_metrics import evaluate, summary
from far_resolution import compare
from score_precision import labels

LINE = "1h_3h"
OUT = base.LOCAL/"far_short_v1"
PLAN = base.ROOT/"experiments/far_reduction/short_plan.md"
CASES = ("trend", "polarity", "both", "spatial")


def contrast(f, case):
    # raw log-counts and three density scales: 3 time bands + 2 polarities
    parts = []
    for start in (25,30,39,48):
        a,b,c,pos,neg = f[:,start:start+5].split(1,dim=1)
        if case != "polarity":
            parts.extend((b-a,c-b))
        if case != "trend":
            parts.append(pos-neg)
    return torch.cat(parts,1)


def fit(seed, case, f, z, y, rec):
    dest = OUT/str(seed)/case
    net = torch.nn.Conv2d(f.size(1),2,1,bias=False).cuda()
    if not (dest/"run.json").exists():
        start = time.perf_counter()
        torch.nn.init.zeros_(net.weight)
        pos = z.new_tensor(rec["pos_weight"])[:,None,None]
        opt = torch.optim.AdamW(net.parameters(), lr=.01, weight_decay=.01)
        order = batch_order(NTRAIN, True).cuda().split(64)
        best,curve = -1, []
        for epoch in range(21):
            total = z.new_zeros(())
            if epoch:
                for ids in order:
                    opt.zero_grad(set_to_none=True)
                    pred = z[ids]+net(f[ids])
                    cost = spatial_cost(pred,y[ids]) if case=="spatial" else (
                        F.binary_cross_entropy_with_logits(pred,y[ids],pos_weight=pos))
                    cost = cost + .001*net.weight.square().sum()
                    cost.backward()
                    torch.nn.utils.clip_grad_norm_(net.parameters(),1.,error_if_nonfinite=True)
                    opt.step()
                    total += cost.detach()*len(ids)
            with torch.no_grad():
                pred = z[NTRAIN:] + net(f[NTRAIN:])
                ap = float(approx_ap(pred,y[NTRAIN:]))
                val = float(F.binary_cross_entropy_with_logits(pred,y[NTRAIN:],pos_weight=pos))
                if ap > best:
                    best,chosen,state = ap,epoch,net.weight.detach().cpu().clone()
            curve.append(dict(epoch=epoch,validation=val,train=float(total/NTRAIN) if epoch else None,
                              ap=ap,seconds=time.perf_counter()-start))
            if stopping([-r["ap"] for r in curve], patience=5, delta=1e-5):
                break
        dest.mkdir(exist_ok=True,parents=True)
        torch.save(dict(weight=state),dest/"model.pt")
        base.save(dest/"run.json",dict(curve=curve,chosen=chosen,case=case,line=LINE,seed=seed,
                  parameters=state.numel(),seconds=curve[-1]["seconds"],updates=len(order)*epoch,
                  parent=rec["sha256"],sha256=digest(dest/"model.pt")))
    saved = base.read(dest/"run.json")
    base.require(saved["sha256"]==digest(dest/"model.pt") and rec["sha256"]==saved["parent"],
                 "短临权重不一致")
    net.load_state_dict(torch.load(dest/"model.pt",map_location="cpu",weights_only=True))
    with torch.no_grad():
        return view(z[NTRAIN:]+net(f[NTRAIN:]))


def main():
    x,archive,cfg,fields,_,prior = prepare()
    config = dict(plan=digest(PLAN),trainer=digest(Path(__file__)),source=digest(PREV/"config.json"),
                  cases=list(CASES),test_evaluated=False)
    if not OUT.exists():
        OUT.mkdir()
        base.save(OUT/"config.json",config)
    base.require(config==base.read(OUT/"config.json"),"短临配置不一致")
    with archive:
        _,ys = labels(archive,LINE)
        y = get_line(archive,LINE)
        for seed in SEEDS:
            torch.manual_seed(seed)
            a,rec = logits(x,LINE,seed,cfg["parent"][LINE],TRAIN)
            a += prior[slice(*TRAIN)]-prior[-1]
            z = torch.cat((a,logits(x,LINE,seed,cfg["parent"][LINE],VAL)[0]))
            out = {}
            for case in ("parent",*CASES):
                p = view(z[NTRAIN:]) if case=="parent" else fit(seed,case,contrast(fields[False],case),z,y,rec)
                out[case] = {}
                for key, func in (("main",evaluate),("fine",compare)):
                    rows = [func(prob, truth, None if case=="parent" else out["parent"][key]["heads"][i])
                            for i,(prob,truth) in enumerate(zip(p,ys,strict=True))]
                    s = summary(rows)
                    out[case][key] = dict(heads=rows,summary=s)
                    print(seed,case,key,*(round(s[k],6) for k in ("best_CSI","best_FAR","best_POD",
                          "strict_FAR","strict_fp","exact_fp","transfer_POD","transfer_FAR")),flush=True)
            base.save(OUT/f"{seed}.json",out)


if __name__=="__main__":
    main()
