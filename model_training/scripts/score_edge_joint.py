"""Evaluate independent end-to-end runs under exactly the same rules as edge_v1."""
from pathlib import Path

import torch
from scipy.ndimage import maximum_filter

from train_edge_joint import (PARENT, OUT, LINES, SEEDS, VAL, TRAIN, BATCH, CASES, Joint,
                              prepare, run_batch, base, digest)
from score_storm import predict
from score_edge import evaluate, aggregate, labels, select


@torch.no_grad()
def inference(line, seed, case, x, prior, obs):
    path = OUT/line/str(seed)/case
    rec = base.read(path/"run.json")
    base.require(rec["sha256"]==digest(path/"model.pt") and
                 (line,seed,case)==(rec["line"],rec["seed"],rec["case"]), "权重或配置不符")
    net = Joint(line).to(x.device).eval()
    net.load_state_dict(torch.load(path/"model.pt",map_location="cpu",weights_only=True))
    ids = torch.arange(VAL[0]-TRAIN[0],VAL[1]-TRAIN[0],device=x.device)
    preds = [run_batch(net,line,x,prior,obs,idx)[0].cpu() for idx in ids.split(BATCH)]
    return torch.cat(preds).sigmoid().movedim(1,0).reshape(-1,len(ids),4615).numpy(),rec


def main():
    x,archive,prior,obs = prepare()
    products = {}
    with archive:
        for line in LINES:
            rates,ys = labels(archive,line)
            near = maximum_filter(ys.reshape(len(ys),-1,65,71),size=(1,1,5,5),
                                  mode="constant").reshape(ys.shape)
            chosen = base.read(PARENT/"summary.json")["products"][line]["selected"]
            pairs = {case:[] for case in ("parent",*CASES)}
            for seed in SEEDS:
                ref = base.read(PARENT/f"{line}_{seed}_{chosen}.json")
                for case in pairs:
                    if case=="parent":
                        pred,rec = predict(PARENT,line,seed,chosen,x)
                    else:
                        pred,rec = inference(line,seed,case,x,prior,obs)
                    base.require(rec["pos_weight"]==ref["record"]["pos_weight"],"权重不一致")
                    heads = [evaluate(y,p,n,h,float(r)) for y,p,n,h,r in
                             zip(ys,pred,near,ref["heads"],rates)]
                    if case=="parent":
                        base.require(all(a["scan"]==b["scan"] for a,b in zip(heads,ref["heads"])),
                                     "原对照扫描不符")
                    s = aggregate(heads)
                    pairs[case].append(s)
                    path = OUT/line/str(seed)/case
                    path.mkdir(exist_ok=True,parents=True)
                    base.save(path/"validation.json",dict(line=line,seed=seed,case=case,
                              sha256=rec["sha256"],chosen=rec["chosen"],heads=heads,summary=s))
                    print(line,seed,case,s["best_CSI"],s["matched_precision"],s["strict_fp"],
                          s["ap"],s["n90"],flush=True)
            products[line] = select(pairs)
            print(line,products[line]["selected"],products[line]["reasons"],flush=True)
    base.save(OUT/"summary.json",dict(config=digest(OUT/"config.json"),scorer=digest(Path(__file__)),
              common_scoring=digest(Path(__file__).with_name("score_edge.py")),
              products=products,test_evaluated=False))


if __name__=="__main__":
    main()
