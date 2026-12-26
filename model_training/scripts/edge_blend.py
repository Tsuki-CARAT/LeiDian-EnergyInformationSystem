"""Post-hoc validation diagnostic. Same-seed, uniform raw probability averaging only."""
from pathlib import Path

import numpy as np
from scipy.ndimage import maximum_filter

from score_edge_joint import inference, predict, prepare, OUT, LINES, SEEDS, PARENT, CASES, labels
from score_edge import aggregate, evaluate, select, base, digest

BLEND = base.LOCAL/"edge_blend_v1"


def main():
    x,archive,prior,obs = prepare()
    products = {}
    BLEND.mkdir(exist_ok=True)
    with archive:
        for line in LINES:
            rates,ys = labels(archive,line)
            near = maximum_filter(ys.reshape(len(ys),-1,65,71),size=(1,1,5,5),mode="constant").reshape(ys.shape)
            parent = base.read(PARENT/"summary.json")["products"][line]["selected"]
            pairs = {"parent":[],"uniform":[]}
            for seed in SEEDS:
                ref = base.read(PARENT/f"{line}_{seed}_{parent}.json")
                prob,rec = predict(PARENT,line,seed,parent,x)
                total = prob.astype(np.float64)
                versions = [rec["sha256"]]
                for c in CASES:
                    p,r = inference(line,seed,c,x,prior,obs)
                    total += p
                    versions.append(r["sha256"])
                for case,ps in (("parent",prob),("uniform",(total/len(versions)).astype(np.float32))):
                    heads = [evaluate(y,p,n,h,float(rate)) for y,p,n,h,rate in
                             zip(ys,ps,near,ref["heads"],rates)]
                    s = aggregate(heads)
                    pairs[case].append(s)
                    base.save(BLEND/f"{line}_{seed}_{case}.json",dict(components=versions if case=="uniform"
                              else versions[:1],heads=heads,summary=s,seed=seed,line=line,case=case))
                    print(line,seed,case,s["best_CSI"],s["matched_precision"],s["strict_fp"],
                          s["exact_fp"],s["transfer_CSI"],flush=True)
            products[line] = select(pairs)
            print(line,products[line]["reasons"],flush=True)
    base.save(BLEND/"summary.json",dict(exploratory=True,scorer=digest(Path(__file__)),
              config=digest(OUT/"config.json"),components=["parent",*CASES],weights=[.25]*4,
              products=products,test_evaluated=False))


if __name__=="__main__":
    main()
