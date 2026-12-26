"""Learn low-capacity spatial corrections from pre-origin history only."""
from pathlib import Path
import time

import torch
from torch import nn
from torch.nn import functional as F

from train_far import (base, VAL, TRAIN, NTRAIN, PARENT, LINES, SEEDS, get_line, logits, digest,
                       approx_ap, batch_order, spatial_cost, stopping, load_data, frame_weights)

OUT = base.LOCAL/"far_history_v2"
PLAN = base.ROOT/"experiments/far_reduction/history_plan.md"
CASES = ("recent", "long", "balanced", "rank")


def features(counts, ids):
    active = (counts.float() > 0).float()
    w = 1/(8+active.sum((-1, -2), keepdim=True))
    def prefix(v):
        return torch.cat((torch.zeros_like(v[:1]), v.cumsum(0)))
    integral = prefix(active*w)
    parts = []
    for length in (4, 24, 96, 288):
        start = (ids-length).clamp_min(0)
        history = (integral[ids]-integral[start]).clamp_min(0)
        rate = history[:, None]*(4615/(ids-start))[:,None,None,None]
        fields = [rate]+[F.avg_pool2d(rate,k,1,k//2,count_include_pad=False) for k in (3,9)]
        parts.extend([t.log1p() for t in fields])
    return torch.cat(parts, 1).contiguous(memory_format=torch.channels_last)


class Adjust(nn.Module):
    def __init__(self, h, recent):
        super().__init__()
        self.slope = nn.Parameter(torch.ones(1,h,1,1))
        self.local = nn.Conv2d(6 if recent else 12, h, 1)
        nn.init.zeros_(self.local.weight)
        nn.init.zeros_(self.local.bias)

    def forward(self, x, z):
        return self.slope.clamp(.15, 1.5)*z + self.local(x[:, :self.local.in_channels])


def fit(line, seed, case, x, y, z, rec):
    dest = OUT/line/str(seed)/case
    if (dest/"run.json").exists():
        r = base.read(dest/"run.json")
        base.require(digest(dest/"model.pt")==r["sha256"] and r["parent"]==rec["sha256"], "版本不符")
        return
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    start = time.perf_counter()
    pos = z.new_tensor(rec["pos_weight"])[:,None,None]
    net = Adjust(y.size(1),case=="recent").cuda()
    opt = torch.optim.AdamW(net.parameters(), lr=.01, weight_decay=.01)
    w = frame_weights(y[:NTRAIN]) if line=="3h_8" else y.new_ones((NTRAIN,1))
    if case == "balanced":
        factor = (1+y[:NTRAIN].sum((-1,-2))/32).reciprocal()
        w = w*(factor/factor.mean(0))
    order = batch_order(NTRAIN, True).cuda().split(64)
    best, curve = -1, []
    for epoch in range(21):
        total = z.new_zeros(())
        if epoch:
            for ids in order:
                opt.zero_grad(set_to_none=True)
                pred = net(x[ids], z[ids])
                cls = F.binary_cross_entropy_with_logits(pred,y[ids],pos_weight=pos,reduction="none")
                loss = (cls.mean((-1,-2))*w[ids]).mean()
                if case == "rank":
                    loss = loss+.1*spatial_cost(pred,y[ids])
                loss.backward()
                torch.nn.utils.clip_grad_norm_(net.parameters(), 1., error_if_nonfinite=True)
                opt.step()
                total += loss.detach()*len(ids)
        with torch.no_grad():
            pred = net(x[NTRAIN:], z[NTRAIN:])
            ap = float(approx_ap(pred, y[NTRAIN:]))
            v = float(F.binary_cross_entropy_with_logits(pred, y[NTRAIN:], pos_weight=pos))
            if ap > best:
                best, chosen = ap, epoch
                state = {k:r.detach().cpu().clone() for k,r in net.state_dict().items()}
        curve.append(dict(epoch=epoch, ap=ap, validation=v, seconds=time.perf_counter()-start,
                          train=float(total/NTRAIN) if epoch else None))
        if stopping([-r["ap"] for r in curve], patience=5, delta=1e-5):
            break
    dest.mkdir(exist_ok=True,parents=True)
    torch.save(state,dest/"model.pt")
    base.save(dest/"run.json",dict(line=line,seed=seed,case=case,chosen=chosen,curve=curve,
              seconds=curve[-1]["seconds"], pos_weight=rec["pos_weight"], updates=len(order)*epoch,
              peak_mib=torch.cuda.max_memory_allocated()/2**20, parent=rec["sha256"],
              parameters=sum(p.numel() for p in net.parameters()), sha256=digest(dest/"model.pt")))
    print(line,seed,case,chosen,round(best,6),round(curve[-1]["seconds"],1),flush=True)


def main():
    x, archive, prior = load_data(PARENT)
    cfg = dict(plan=digest(PLAN),trainer=digest(Path(__file__)),cases=list(CASES),
               parent=digest(PARENT/"summary.json"), test_evaluated=False, seeds=list(SEEDS),
               train=list(TRAIN), validation=list(VAL),batch=64,lr=.01,epochs=20)
    if not OUT.exists():
        OUT.mkdir()
        base.save(OUT/"config.json",cfg)
    base.require(cfg==base.read(OUT/"config.json"), "配置变化")
    with archive:
        counts = torch.as_tensor(archive["lightning_count"][:VAL[1]],device=x.device)
        ids = torch.cat([torch.arange(*s, device=x.device) for s in (TRAIN,VAL)])
        f = features(counts,ids)
        for line in LINES:
            y = get_line(archive,line)
            case = base.read(PARENT/"summary.json")["products"][line]["selected"]
            for seed in SEEDS:
                a, rec = logits(x,line,seed,case,TRAIN)
                if rec.get("bias"):
                    a += prior[slice(*TRAIN)]-prior[-1]
                z = torch.cat((a, logits(x,line,seed,case,VAL)[0]))
                del a
                for name in CASES:
                    fit(line,seed,name,f,y,z,rec)
                del z
            del y


if __name__=="__main__":
    main()
