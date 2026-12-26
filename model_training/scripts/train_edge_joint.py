"""End-to-end follow-up. Only train and validation origins are forwarded."""
import time
from pathlib import Path

import torch
from torch import nn
from torch.nn import functional as F

from train_edge import (PARENT, NTRAIN, SEEDS, LINES, Decoder, TRAIN, VAL, BATCH, VARIANTS,
                        digest, base, batch_order, observed, frame_weights, snapshots, stopping, load_data)
from train_storm import Forecast, weight

PLAN = base.ROOT/"experiments/edge_refinement/joint_plan.md"
OUT = base.LOCAL/"edge_joint_v1"
CASES = ("spatial","boundary","regime")


class Joint(nn.Module):
    def __init__(self, line):
        super().__init__()
        heads = len(base.WINDOWS[line])
        self.backbone = Forecast(heads,VARIANTS[line])
        self.detail = Decoder(heads,"pyramid")

    def forward(self, x, observations, bias=None):
        high = []
        def tap(layer, inputs):
            high.append(inputs[0][:,:,:65,:71])
        hook = self.backbone.decoder[-1].register_forward_pre_hook(tap)
        try:
            z,c,p,load,aux = self.backbone(x)
        finally:
            hook.remove()
        z = z+self.detail(torch.cat([high[0],observations],1))
        if bias is not None:
            z = z+bias
        return z,c,p,load,aux


def approx_ap(z,truth,bins=4096):
    """Tie-aware AP with uniform logit bins, only for selecting epochs."""
    h = z.size(1)
    idx = (((z+16)*(bins/32)).long().clamp_(0,bins-1)).transpose(0,1).reshape(h,-1)
    hist = z.new_zeros((h,bins))
    hist.scatter_add_(1,idx,truth.transpose(0,1).reshape(h,-1))
    all_n = torch.zeros_like(hist)
    all_n.scatter_add_(1,idx,torch.ones_like(idx,dtype=z.dtype))
    hits = hist.flip(1).double()
    prec = hits.cumsum(1)/all_n.flip(1).double().cumsum(1).clamp_min(1)
    return ((hits*prec).sum(1)/hits.sum(1).clamp_min(1)).mean()


def joint_loss(out,y,pos,factors,obs,case):
    z,c,p,_,aux = out
    truth = y[:,0]
    cls = F.binary_cross_entropy_with_logits(z,truth,pos_weight=pos[:,None,None],reduction="none")
    if case=="boundary":
        hard = (truth==0)&((F.max_pool2d(truth,5,1,2)>0)|(obs[:,8:9]>0))
        cls = cls*(1+hard.float())
    reg = F.smooth_l1_loss(c,y[:,1],reduction="none")+F.smooth_l1_loss(p,y[:,2],reduction="none")
    return ((cls.mean((-1,-2))*factors).mean()+.1*(reg*truth).sum()/truth.sum().clamp_min(1)+.01*aux)


def prepare(create=False):
    x,archive,prior = load_data(PARENT)
    cfg = dict(parent=digest(PARENT/"summary.json"),plan=digest(PLAN),trainer=digest(Path(__file__)),
               edge=digest(Path(__file__).with_name("train_edge.py")),cap=12,patience=4,min_delta=.00001,
               seeds=list(SEEDS),train=list(TRAIN),validation=list(VAL),lr=.001,weight_decay=.01,
               batch=BATCH,cases=list(CASES),test_evaluated=False)
    if create and not OUT.exists():
        OUT.mkdir()
        base.save(OUT/"config.json",cfg)
    base.require(base.read(OUT/"config.json")==cfg,"运行版本变化")
    counts = torch.as_tensor(archive["lightning_count"][:VAL[1]],device=x.device,dtype=torch.float32)
    idx = torch.arange(TRAIN[0],VAL[1],device=x.device)
    obs = torch.cat([observed(counts,i) for i in idx.split(64)])
    return x,archive,prior,obs


def run_batch(net,line,x,prior,obs,idx):
    bias = None
    if line=="1h_3h":
        bias = prior[(idx+TRAIN[0]).clamp_max(TRAIN[1])]
    return net(snapshots(x,idx,VARIANTS[line]),obs[idx],bias)


def fit(line,case,seed,x,prior,obs,train,val):
    dest = OUT/line/str(seed)/case
    if (dest/"run.json").exists():
        base.require(base.read(dest/"run.json")["sha256"]==digest(dest/"model.pt"),"模型版本变化")
        return
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    torch.cuda.synchronize()
    start = time.perf_counter()
    model = Joint(line).cuda()
    opt = torch.optim.AdamW(model.parameters(),lr=.001,weight_decay=.01)
    pos = weight(train[:,0].mean((0,2,3)),VARIANTS[line])
    factors = frame_weights(train[:,0]) if line=="3h_8" else train.new_ones((NTRAIN,1))
    if case=="regime":
        activity = (obs[:NTRAIN,0]>0).sum((1,2)).float()
        scale = (1+activity/32).rsqrt()
        factors = factors*(scale/scale.mean())[:,None]
    order = batch_order(NTRAIN,line=="1h_24").cuda().split(BATCH)
    val_ids = (torch.arange(len(val),device=x.device)+VAL[0]-TRAIN[0]).split(BATCH)
    best,curve = -1.,[]
    for epoch in range(1,13):
        model.train()
        total = x.new_zeros(())
        for ids in order:
            opt.zero_grad(set_to_none=True)
            pred = run_batch(model,line,x,prior,obs,ids)
            cur = joint_loss(pred,train[ids],pos,factors[ids],obs[ids],case)
            cur.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True)
            opt.step()
            total += cur.detach()*len(ids)
        with torch.no_grad():
            model.eval()
            total_v = x.new_zeros(())
            logits = []
            for i,ids in enumerate(val_ids):
                out = run_batch(model,line,x,prior,obs,ids)
                total_v += base.objective(out,val[i*BATCH:i*BATCH+len(ids)],pos)*len(ids)
                logits.append(out[0])
            ap = float(approx_ap(torch.cat(logits),val[:,0]))
            base.require(0<=ap<=1.000001 and bool(torch.isfinite(total_v)),"验证异常")
            if ap>best:
                chosen,best = epoch,ap
                state = {k:v.detach().cpu().clone() for k,v in model.state_dict().items()}
        curve.append(dict(epoch=epoch,train=float(total/NTRAIN),validation=float(total_v/len(val)),
                          ap=ap,seconds=time.perf_counter()-start))
        if stopping([-r["ap"] for r in curve],delta=.00001,patience=4):
            break
    dest.mkdir(exist_ok=True,parents=True)
    torch.save(state,dest/"model.pt")
    base.save(dest/"run.json",dict(case=case,line=line,seed=seed,sha256=digest(dest/"model.pt"),
              parameters=sum(p.numel() for p in model.parameters()),pos_weight=pos.tolist(),curve=curve,
              chosen=chosen,epochs=epoch,seconds=curve[-1]["seconds"],updates=len(order),
              peak_mib=torch.cuda.max_memory_allocated()/2**20))
    print(line,case,seed,epoch,chosen,round(best,6),round(curve[-1]["seconds"],1),flush=True)


def main():
    x,archive,prior,obs = prepare(True)
    with archive:
        for line in LINES:
            train,val = [base.targets(archive,line,*r).cuda() for r in (TRAIN,VAL)]
            for case in CASES:
                for seed in SEEDS:
                    fit(line,case,seed,x,prior,obs,train,val)
            del train,val


if __name__=="__main__":
    main()
