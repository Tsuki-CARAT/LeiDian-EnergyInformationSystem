"""Paired residual-decoder experiments. Only the parent training and validation origins."""
import argparse
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from score_storm import load_model
from train_storm import (base, digest, load_data, SEEDS, VARIANTS, BATCH, TRAIN, VAL,
                         batch_order, frame_weights, stopping, snapshots)

PARENT = base.LOCAL/"storm_v1"
PLAN = base.ROOT/"experiments/edge_refinement/plan.md"
LINES = ("1h_3h","3h_8","1h_24")
HARD = {"hard15":1.5, "hard20":2., "hard30":3., "edge":2.}
TV = {"tv50":.5, "tv60":.6, "tv70":.7, "tv80":.8}
CASES = ("point","hard15","hard20","hard30",*TV,"local","pyramid","wide","history","edge")
NTRAIN = TRAIN[1]-TRAIN[0]


def run_folder():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run",default="edge_v1")
    name = parser.parse_args().run
    base.require(name.startswith("edge_") and name.isidentifier(), "请指定 edge_ 开头的运行名")
    return base.LOCAL/name


class Decoder(nn.Module):
    """Full-resolution residual with an optional second spatial scale."""
    def __init__(self, heads, case):
        super().__init__()
        width = 64 if case=="wide" else 16
        self.multiscale = case in ("pyramid","wide","edge")
        k = 3 if self.multiscale or case=="local" else 1
        self.high = nn.Sequential(nn.Conv2d(48 if case=="history" else 28,width,k,padding=k//2),nn.GELU())
        if self.multiscale:
            self.low = nn.Sequential(nn.AvgPool2d(2,2,ceil_mode=True),
                                     nn.Conv2d(width,width*2,3,padding=1),nn.GELU(),
                                     nn.Conv2d(width*2,width,3,padding=1),nn.GELU())
            self.merge = nn.Sequential(nn.Conv2d(width*2,width,3,padding=1),nn.GELU())
        self.readout = nn.Conv2d(width,heads,1)
        nn.init.zeros_(self.readout.weight)
        nn.init.zeros_(self.readout.bias)

    def forward(self, x):
        hi = self.high(x)
        if self.multiscale:
            lo = F.interpolate(self.low(hi),size=hi.shape[-2:],mode="bilinear",align_corners=False)
            hi = self.merge(torch.cat([hi,lo],1))
        return self.readout(hi)


def observed(counts, origins, history=False):
    """Order: t-1 through t-4, 5x5 density, counts at 1/3h, 13x13 density, optional t-5..t-24."""
    lag = torch.arange(1,25 if history else 13,device=counts.device)
    x = counts[origins[:,None]-lag]
    active = (x[:,:4]>0).float()
    def density(y,k):
        return torch.log1p(100*F.avg_pool2d(y,k,1,k//2,count_include_pad=False))
    parts = [x[:,:4].log1p(),density(active,5),x[:,:4].sum(1,keepdim=True).log1p(),
             x[:,:12].sum(1,keepdim=True).log1p(),density(active[:,:2],13)]
    if history:
        parts.append(x[:,4:].log1p())
    return torch.cat(parts,1)


def hard_mask(y, logit, obs):
    near = F.max_pool2d(y,5,1,2)>0
    return (y==0) & (near | (obs[:,8:9]>0) | (logit.sigmoid()>=.2))


def loss(z, y, pos, factors, case, hard=None):
    b = F.binary_cross_entropy_with_logits(z,y,pos_weight=pos[:,None,None],reduction="none")
    if case in HARD:
        b = b*(1+(HARD[case]-1)*hard.float())
    bce = (b.mean((-1,-2))*factors).mean()
    if case not in TV:
        return bce
    beta = TV[case]
    p = z.sigmoid()
    axes = (0,2,3)
    tp = (p*y).sum(axes)
    fp,fn = p.sum(axes)-tp,y.sum(axes)-tp
    return .8*bce+.2*(1-(tp+1)/(tp+beta*fp+(1-beta)*fn+1)).mean()


def prepare(root, create=False):
    x,archive,prior = load_data(PARENT)
    old = base.read(PARENT/"summary.json")["products"]
    cfg = dict(plan=digest(PLAN), trainer=digest(Path(__file__)), source=digest(PARENT/"settings.json"),
               parent=digest(PARENT/"summary.json"), parent_index=digest(PARENT/"candidate_index.json"),
               parents={k:old[k]["selected"] for k in LINES}, cases=list(CASES), seeds=list(SEEDS),
               train=list(TRAIN), validation=list(VAL), test_evaluated=False, batch=BATCH,
               lr=.001, weight_decay=.01, epochs=12, delta=1e-5, patience=4, hard=HARD, tv_fp=TV,
               torch=str(torch.__version__),cuda=torch.version.cuda,device=torch.cuda.get_device_name())
    if create and not root.exists():
        root.mkdir()
        base.save(root/"config.json",cfg)
    base.require(base.read(root/"config.json")==cfg,"配置、代码或数据变化，请指定另一运行名")
    return x,archive,prior,cfg


@torch.no_grad()
def encode(x, origins, line, seed, parent, prior):
    """Capture the input of the existing 1x1 classifier, without mutating its weights."""
    net, bias, rec = load_model(PARENT,line,seed,parent,x.device)
    cache = []
    def grab(module, args):
        cache.append(args[0][:,:,:65,:71].contiguous())
    hook = net.decoder[-1].register_forward_pre_hook(grab)
    logits = []
    try:
        for steps in origins.split(BATCH):
            z = net(snapshots(x,steps-TRAIN[0],VARIANTS[line]))[0]
            if bias is not None:
                # Same time-dependent prior as training. Validation always gets the frozen map.
                z = z + prior[steps.clamp_max(TRAIN[1])]
            logits.append(z)
    finally:
        hook.remove()
    return torch.cat(cache),torch.cat(logits),rec


def build_data(x, archive, prior, cfg, line, seed, validation_only=False):
    ranges = (VAL,) if validation_only else (TRAIN,VAL)
    ids = torch.cat([torch.arange(*r,device=x.device) for r in ranges])
    hidden,z,rec = encode(x,ids,line,seed,cfg["parents"][line],prior)
    counts = torch.as_tensor(archive["lightning_count"][:VAL[1]],device=x.device,dtype=torch.float32)
    obs = torch.cat([observed(counts,i,True) for i in ids.split(64)])
    inputs = torch.cat([hidden,obs],1)
    del hidden
    if validation_only:
        return inputs,z,rec
    packed = archive[base.PRODUCT_ARRAYS[line][0]]
    y = torch.cat([torch.as_tensor(base.unpack_head(packed[:,slice(*r)]),device=x.device,
                   dtype=torch.float32).transpose(0,1).reshape(-1,len(rec["pos_weight"]),65,71) for r in ranges])
    hard = torch.cat([hard_mask(y[s],z[s],obs[s]) for s in
                      (slice(i,min(i+64,NTRAIN)) for i in range(0,NTRAIN,64))])
    factors = frame_weights(y[:NTRAIN]) if line=="3h_8" else y.new_ones(y[:NTRAIN].shape[:2])
    return inputs,z,rec,y,hard,factors


def features(inputs, idx, case):
    cols = 48 if case=="history" else 28
    return inputs[idx,:cols].contiguous(memory_format=torch.channels_last)


@torch.no_grad()
def validation_loss(model, inputs, z, y, pos, case):
    total = z.new_zeros(())
    for start in range(NTRAIN,len(y),BATCH):
        s = slice(start,min(start+BATCH,len(y)))
        pred = z[s] if model is None else z[s]+model(features(inputs,s,case))
        total += F.binary_cross_entropy_with_logits(pred,y[s],pos_weight=pos[:,None,None],
                                                   reduction="sum")
    return float(total/y[NTRAIN:].numel())


def fit(root,line,seed,case,data,base_loss,order):
    inputs,z,rec,y,hard,factors = data
    path = root/line/str(seed)/case
    if (path/"run.json").exists():
        record = base.read(path/"run.json")
        base.require(digest(path/"model.pt")==record["sha256"] and rec["sha256"]==record["parent_sha256"],
                     "权重版本变化")
        return
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    torch.cuda.synchronize()
    start = time.perf_counter()
    pos = z.new_tensor(rec["pos_weight"])
    model = Decoder(len(pos),case).to(device=z.device,memory_format=torch.channels_last)
    opt = torch.optim.AdamW(model.parameters(),lr=.001,weight_decay=.01)
    best,chosen = base_loss,0
    state = {k:v.detach().cpu().clone() for k,v in model.state_dict().items()}
    curve = [dict(epoch=0,train=None,validation=best,seconds=0.)]
    for epoch in range(1,13):
        model.train()
        total = z.new_zeros(())
        for idx in order:
            opt.zero_grad(set_to_none=True)
            pred = z[idx]+model(features(inputs,idx,case))
            value = loss(pred,y[idx],pos,factors[idx],case,hard[idx] if case in HARD else None)
            value.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(),1.,error_if_nonfinite=True)
            opt.step()
            total += value.detach()*len(idx)
        model.eval()
        score = validation_loss(model,inputs,z,y,pos,case)
        base.require(np.isfinite(score),"验证损失异常")
        if score<best:
            best,chosen = score,epoch
            state = {k:v.detach().cpu().clone() for k,v in model.state_dict().items()}
        curve.append(dict(epoch=epoch,train=float(total/NTRAIN),validation=score,
                          seconds=time.perf_counter()-start))
        if stopping([r["validation"] for r in curve],patience=4,delta=1e-5):
            break
    path.mkdir(parents=True,exist_ok=True)
    torch.save(state,path/"model.pt")
    base.save(path/"run.json",dict(line=line,seed=seed,case=case,chosen=chosen,epochs=epoch,
              seconds=curve[-1]["seconds"],curve=curve,peak_mib=torch.cuda.max_memory_allocated()/2**20,
              parameters=sum(p.numel() for p in model.parameters()),parent_parameters=rec["parameters"],
              parent_sha256=rec["sha256"],sha256=digest(path/"model.pt"),updates=len(order),
              pos_weight=rec["pos_weight"]))
    print(line,seed,case,"epochs",epoch,"chosen",chosen,"loss",round(best,7),
          "seconds",round(curve[-1]["seconds"],1),flush=True)


def main():
    root = run_folder()
    x,archive,prior,cfg = prepare(root,True)
    with archive:
        for line in LINES:
            order = batch_order(NTRAIN,line=="1h_24").cuda().split(BATCH)
            for seed in SEEDS:
                data = build_data(x,archive,prior,cfg,line,seed)
                inputs,z,rec,y,hard,factors = data
                initial = validation_loss(None,inputs,z,y,z.new_tensor(rec["pos_weight"]),"point")
                print(line,seed,"parent",initial,"hard negatives",int(hard.sum()),flush=True)
                for case in CASES:
                    fit(root,line,seed,case,data,initial,order)
                del data,inputs,z,y,hard,factors


if __name__=="__main__":
    main()
