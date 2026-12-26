"""End-to-end ablation of the causal five-minute branch, validation only."""
from pathlib import Path
import time

import torch
from torch import nn

from train_far import (prepare, Correction, OUT as PREV, NTRAIN, TRAIN, VAL, LINES, SEEDS,
                       BATCH, batch_order, frame_weights, approx_ap, base, digest, spatial_cost, stopping)
from train_storm import Forecast, snapshots, VARIANTS, weight, objective

OUT = base.LOCAL/"far_joint_v1"
PLAN = base.ROOT/"experiments/far_reduction/joint_plan.md"
CASES = ("fine", "lightning", "spatial", "coarse")


class FullForecast(nn.Module):
    def __init__(self, line):
        super().__init__()
        self.line = line
        heads = len(base.WINDOWS[line])
        self.backbone = Forecast(heads, VARIANTS[line])
        self.correction = Correction(heads)

    def forward(self, snapshots, features, bias=None):
        z, *rest = self.backbone(snapshots)
        z = self.correction(features, z)
        return (z if bias is None else z+bias, *rest)


def batch(net, case, x, fields, prior, ids):
    # ids in the concatenated train/validation arrays, times in the original timeline.
    t = torch.where(ids < NTRAIN, ids+TRAIN[0], ids-NTRAIN+VAL[0])
    history = snapshots(x, t-TRAIN[0], VARIANTS[net.line])
    f = fields[case == "coarse"][ids].contiguous(memory_format=torch.channels_last)
    if case == "lightning":
        f[:, 9:19] = 0.
    bias = prior[t.clamp_max(TRAIN[1])] if net.line == "1h_3h" else None
    return net(history, f, bias)


def fit(line, seed, case, x, fields, prior, train, val):
    dest = OUT/line/str(seed)/case
    if (dest/"run.json").exists():
        rec = base.read(dest/"run.json")
        base.require(digest(dest/"model.pt")==rec["sha256"], "权重变化")
        return
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    start = time.perf_counter()
    net = FullForecast(line).cuda()
    opt = torch.optim.AdamW(net.parameters(), lr=.001, weight_decay=.01)
    pos = weight(train[:,0].mean((0,2,3)), VARIANTS[line])
    w = frame_weights(train[:,0]) if line=="3h_8" else train.new_ones((NTRAIN,1))
    order = batch_order(NTRAIN, True).cuda().split(BATCH)
    valid = (torch.arange(len(val), device=x.device)+NTRAIN).split(BATCH)
    best, curve = -1., []
    for epoch in range(1, 13):
        net.train()
        total = x.new_zeros(())
        for ids in order:
            opt.zero_grad(set_to_none=True)
            pred = batch(net, case, x, fields, prior, ids)
            y = train[ids]
            loss = objective(pred, y, pos, w[ids])
            if case == "spatial":
                loss = loss+.05*spatial_cost(pred[0], y[:,0])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 1., error_if_nonfinite=True)
            opt.step()
            total += loss.detach()*len(ids)
        net.eval()
        with torch.no_grad():
            ev = x.new_zeros(())
            zs = []
            for ids in valid:
                pred = batch(net, case, x, fields, prior, ids)
                ev += base.objective(pred, val[ids-NTRAIN], pos)*len(ids)
                zs.append(pred[0])
            ap = float(approx_ap(torch.cat(zs), val[:,0]))
            base.require(0<=ap<=1 and bool(ev.isfinite()), "验证异常")
            if ap > best:
                best, chosen = ap, epoch
                state = {k:v.detach().cpu().clone() for k,v in net.state_dict().items()}
        curve.append(dict(epoch=epoch, train=float(total/NTRAIN), validation=float(ev/len(val)),
                          ap=ap, seconds=time.perf_counter()-start))
        if stopping([-r["ap"] for r in curve], patience=4, delta=1e-5):
            break
    dest.mkdir(exist_ok=True, parents=True)
    torch.save(state, dest/"model.pt")
    base.save(dest/"run.json", dict(line=line, seed=seed, case=case, chosen=chosen, curve=curve,
              seconds=curve[-1]["seconds"], pos_weight=pos.tolist(), updates=len(order)*epoch,
              peak_mib=torch.cuda.max_memory_allocated()/2**20,
              parameters=sum(p.numel() for p in net.parameters()), sha256=digest(dest/"model.pt")))
    print(line, seed, case, chosen, round(best, 6), round(curve[-1]["seconds"],1),flush=True)


def main():
    x, archive, _, fields, _, prior = prepare()
    cfg = dict(parent=digest(PREV/"config.json"), plan=digest(PLAN), trainer=digest(Path(__file__)),
               cases=list(CASES), test_evaluated=False)
    if not OUT.exists():
        OUT.mkdir()
        base.save(OUT/"config.json",cfg)
    base.require(cfg==base.read(OUT/"config.json"),"运行配置不符")
    with archive:
        for line in LINES:
            train, val = [base.targets(archive,line,*s).cuda() for s in (TRAIN, VAL)]
            for case in CASES:
                for seed in SEEDS:
                    fit(line, seed, case, x, fields, prior, train, val)
            del train, val


if __name__=="__main__":
    main()
