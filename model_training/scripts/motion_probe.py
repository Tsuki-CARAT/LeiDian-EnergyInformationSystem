"""Train small residual classifiers on frozen forecasts, outside Issue 10."""
from pathlib import Path

import torch
from torch.nn import functional as F

from score_storm import load_model, measure, summary
from precision_metrics import decision
from score_precision import labels
from train_storm import (base, digest, VARIANTS, TRAIN, VAL, SEEDS, BATCH, load_data,
                         batch_order, snapshots, forward, frame_weights)
from train_followup import PR

STORM = base.LOCAL/"storm_v1"
OUT = base.LOCAL/"motion_probe_v1"
PLAN = base.ROOT/"experiments/validation_motion/plan.md"


def translate(grid, shift):
    """Translate each grid separately; discard mass outside the domain."""
    b, h, w = grid.shape
    y = torch.arange(h, device=grid.device)[None,:,None]-shift[:,0,None,None]
    x = torch.arange(w, device=grid.device)[None,None,:]-shift[:,1,None,None]
    valid = (y>=0)&(y<h)&(x>=0)&(x<w)
    flat = (y*w+x).clamp(0,h*w-1)
    return grid.flatten(1).gather(1,flat.flatten(1)).view(b,h,w)*valid


def displacement(old, new):
    b, h, w = old.shape
    smooth = F.avg_pool2d(torch.stack([old,new],1),3,1,1)
    a, z = smooth.unbind(1)
    size = (2*h-1, 2*w-1)
    cross = torch.fft.rfft2(z,s=size)*torch.fft.rfft2(a,s=size).conj()
    corr = torch.fft.irfft2(cross,s=size)
    offsets = sorted(((i,j) for i in range(-6,7) for j in range(-6,7)),
                     key=lambda ij: ij[0]**2+ij[1]**2)
    shifts = torch.tensor(offsets,device=old.device)
    denom = a.flatten(1).norm(dim=1)*z.flatten(1).norm(dim=1)
    scores = corr[:,shifts[:,0],shifts[:,1]]/denom.clamp_min(1e-8)[:,None]
    best = scores.max(1).values
    idx = (scores>=best[:,None]-1e-6).long().argmax(1)
    valid = (best>=.3)&(old.sum((1,2))>=3)&(new.sum((1,2))>=3)
    return shifts[idx]*valid[:,None]


def fields(counts, origins):
    hist = counts[origins[:,None]+torch.arange(-4,0,device=origins.device)]
    old, new = [(part>0).any(1).float() for part in hist.chunk(2,1)]
    delta = displacement(old,new)
    advected = (new+translate(new,delta)+translate(new,2*delta))/3
    both = torch.stack((new,advected),1)
    f = torch.stack([F.avg_pool2d(both,k,1,k//2,count_include_pad=False) for k in (5,11,21)],2)
    return torch.log1p(100*f), delta


@torch.no_grad()
def logits(x, line, seed, case, bounds):
    net, bias, rec = load_model(STORM,line,seed,case,x.device)
    idx = torch.arange(*bounds,device=x.device)-TRAIN[0]
    z = [forward(net,snapshots(x,ids,VARIANTS[line]),bias)[0] for ids in idx.split(BATCH)]
    return torch.cat(z), rec


def residual(f, coef):
    return F.conv2d(f,coef[:,:,None,None])


def fit(z, y, f, weights, line, seed):
    torch.manual_seed(seed)
    n = TRAIN[1]-TRAIN[0]
    train, val = y[:n], y[n:]
    coeff = torch.nn.Parameter(z.new_zeros((z.shape[1],3)))
    opt = torch.optim.AdamW([coeff],lr=.003,weight_decay=.01)
    order = batch_order(n,line=="1h_24").to(z.device).split(BATCH)
    w = frame_weights(train) if line=="3h_8" else z.new_ones(train.shape[:2])
    pos = z.new_tensor(weights)[:,None,None]
    best, curve = float("inf"), []
    for epoch in range(1,7):
        total = z.new_zeros(())
        for ids in order:
            opt.zero_grad(set_to_none=True)
            pred = z[ids]+residual(f[ids],coeff)
            losses = F.binary_cross_entropy_with_logits(pred,train[ids],pos_weight=pos,reduction="none")
            loss = (losses.mean((-1,-2))*w[ids]).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_([coeff],1.,error_if_nonfinite=True)
            opt.step()
            total += loss.detach()*len(ids)
        with torch.no_grad():
            pred = z[n:]+residual(f[n:],coeff)
            score = float(F.binary_cross_entropy_with_logits(pred,val,pos_weight=pos))
            curve.append(dict(epoch=epoch,train=float(total/n),validation=score))
            if score<best:
                state, best, chosen = coeff.detach().clone(), score, epoch
    return dict(coefficients=state.tolist(),curve=curve,chosen=chosen)


def evaluate(p, ys, rates, rec, floors):
    heads = [measure(y, pred, float(rate), w, floor, floor)
             for y,pred,rate,w,floor in zip(ys,p,rates,rec["pos_weight"],floors)]
    return heads, {k:v for k,v in summary(heads,rec).items() if k.startswith(("matched_", "best_"))
                   or k in ("feasible","heads","brier","ece")}


def check(rows):
    pair = rows["motion"]
    for key in ("original","static"):
        why = decision(pair,rows[key])
        if why!="达标":
            return key+" 对照 "+why
        if any(r["matched_fp"]>s["matched_fp"] for r,s in zip(pair,rows[key])):
            return key+" 对照误报增加"
    return "值得复验"


def main():
    x, archive, _ = load_data(STORM)
    OUT.mkdir(exist_ok=True)
    config = dict(plan=digest(PLAN), trainer=digest(Path(__file__)), parent=digest(STORM/"summary.json"),
                  train=TRAIN, validation=VAL, seeds=SEEDS, test_evaluated=False)
    products = base.read(STORM/"summary.json")["products"]
    with archive:
        counts = torch.as_tensor(archive["lightning_count"][:VAL[1]],device=x.device,dtype=torch.float32)
        origins = torch.cat([torch.arange(*bounds,device=x.device) for bounds in (TRAIN,VAL)])
        chunks,delta = zip(*(fields(counts,idx) for idx in origins.split(64)))
        features = torch.cat(chunks)
        moves = torch.cat(delta).any(1)
        n = TRAIN[1]-TRAIN[0]
        config.update(moved_train=int(moves[:n].sum()), moved_val=int(moves[n:].sum()))
        del chunks, counts
        for line in VARIANTS:
            case = products[line]["selected"]
            rates, ys = labels(archive,line)
            packed = archive[base.PRODUCT_ARRAYS[line][0]]
            y = torch.cat([torch.as_tensor(base.unpack_head(packed[:,slice(*bounds)]),
                           device=x.device,dtype=torch.float32).transpose(0,1).reshape(-1,len(ys),65,71)
                           for bounds in (TRAIN,VAL)])
            pairs = {k:[] for k in ("original","static","motion")}
            for seed in SEEDS:
                a,rec = logits(x,line,seed,case,TRAIN)
                b,_ = logits(x,line,seed,case,VAL)
                z = torch.cat([a,b])
                del a,b
                ref = base.read(PR/"ref"/f"{line}_{seed}"/"validation.json")
                floors = [h["best"]["tp"] for h in ref["heads"]]
                for j, name in enumerate(pairs):
                    record = {"parent_case":case,"parent_sha256":rec["sha256"],"seed":seed,"line":line}
                    validation = z[n:]
                    if j:
                        f = features[:,j-1]
                        record.update(fit(z,y,f,rec["pos_weight"],line,seed))
                        coef = z.new_tensor(record["coefficients"])
                        validation = validation+residual(f[n:],coef)
                    p = validation.cpu().sigmoid().movedim(1,0).reshape(len(ys),-1,4615).numpy()
                    heads,s = evaluate(p,ys,rates,rec,floors)
                    if not j:
                        base.require(s["best_CSI"]==products[line]["pairs"][case][SEEDS.index(seed)]["best_CSI"],
                                     "上轮模型未复现")
                    pairs[name].append(s)
                    base.save(OUT/f"{line}_{seed}_{name}.json",dict(record,heads=heads,summary=s))
                    print(line,seed,name,s["best_CSI"],s["matched_precision"],s["matched_fp"],flush=True)
                del z, validation
            config[line] = dict(pairs=pairs,verdict=check(pairs))
            del y
    base.save(OUT/"summary.json",config)


if __name__=="__main__":
    main()
