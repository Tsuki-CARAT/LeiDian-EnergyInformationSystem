"""Independent audit of #25 validation decisions and handoff checkpoint inference."""
from pathlib import Path
import argparse
from statistics import mean
import csv
import json
import sys
import numpy as np
import torch

from train_precision import Forecast, base, SEEDS, VAL
from score_precision import model_path, verify_source, labels, score, prepare


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def baseline(root):
    """Replay the six original checkpoints before fitting any #25 variant."""
    verify_source()
    x, archive, _ = prepare()
    published = {(r["product"], r["seed"]): r
                 for r in read(base.ROOT/"results/ablation_summary.json")["rows"] if r["variant"] == "log"}
    n = 0
    with archive:
        for line in base.WINDOWS:
            rates, truth = labels(archive, line)
            for seed in SEEDS:
                row = score(root, x, archive, line, "ref", seed, rates, truth, {})
                ref = published[line, seed]
                if row["record"]["sha256"] != ref["sha256"]:
                    print("本地重训版本与 #9 权重哈希不同", line, seed, row["record"]["sha256"])
                base.require([h["best"]["threshold"] for h in row["heads"]] == ref["thresholds"],
                             "#9 公布的逐头阈值不一致")
                for key in ("CSI", "POD", "FAR", "HSS", "brier", "ECE_10_bins"):
                    values = [h["best"][key] if key in h["best"] else h["ece" if key=="ECE_10_bins" else key]
                              for h in row["heads"]]
                    base.require(abs(mean(values)-ref[key]) < 1e-6, f"#9 公布的 {key} 不一致")
                n += len(row["heads"])
    base.require(n == 68, "基线头数错误")
    print("基线复验通过", n)


def verify(path, root):
    verify_source()
    manifest = read(path/"selected_models.json")
    features, archive, source = base.load_inputs(base.LOCAL/"issue6_v2")
    base.require(source == manifest["source"] and not manifest["test_evaluated"], "数据版本不一致")
    a, b = VAL
    with (path/"heads.tsv").open(encoding="utf8") as f:
        heads = {(r["line"],int(r["seed"]),r["case"],int(r["head"]),r["mode"]):r
                 for r in csv.DictReader(f,delimiter="\t")}
    with (path/"scan.tsv").open(encoding="utf8") as f:
        total = 0
        seen = set()
        for r in csv.DictReader(f,delimiter="\t"):
            total += 1
            key = (r["line"],int(r["seed"]),r["case"],int(r["head"]))
            cut = int(r["cut_pct"])
            base.require(1 <= cut <= 99 and (key,cut) not in seen, "扫描阈值重复或越界")
            seen.add((key,cut))
            tp,fp,fn,tn = [int(r[k]) for k in ("TP","FP","FN","TN")]
            base.require(min(tp,fp,fn,tn)>=0 and tp+fp+fn+tn==334*4615 and
                         tp+fn==int(heads[key+("best",)]["pos"]), "扫描计数异常")
    base.require(total == 99*17*68 and len(heads) == 2*17*68, "阈值或逐头记录不全")
    base.require(set(manifest["products"]) == set(base.WINDOWS), "交接产品不全")
    torch.backends.cudnn.deterministic = True
    torch.set_num_threads(6)
    checks = 0
    cuts = np.array([k/100 for k in range(1,100)], np.float32)
    for line,item in manifest["products"].items():
        base.require(item["seed"] == 2026 and item["product"] == line, "交接版本错误")
        truth = np.unpackbits(archive[base.PRODUCT_ARRAYS[line][0]][:,a:b], count=4615,
                              axis=-1,bitorder="little").astype(bool)
        for variant,seed in [("ref",s) for s in SEEDS]+[(item["variant"],2026)]:
            handoff = seed == 2026 and item["variant"] == variant
            if variant == "ref":
                checkpoint = model_path(root,"ref",line,seed)
                expected = read(checkpoint.parent/(line+"_validation.json"))["sha256"]
                length,mask = 4,[]
            else:
                checkpoint = base.ROOT/item["weights"]
                expected = item["sha256"]
                length,mask = item["history"],item["mask_indices"]
            if handoff:
                base.require(checkpoint == base.ROOT/item["weights"] and expected == item["sha256"],
                             "交接权重路径与摘要不匹配")
            base.require(expected==base.digest(checkpoint), "交接权重版本不符")
            stats = manifest["normalization"]
            vals = features[a-length+1:b].copy()
            vals[..., :8] = np.log1p(vals[..., :8])
            x = torch.tensor(vals,device="cuda")
            x = (x-torch.tensor(stats["mean"],device="cuda")) / torch.tensor(stats["std"],device="cuda")
            x = x.permute(0,3,1,2).contiguous()
            net = Forecast(len(truth),variant).cuda().eval()
            net.load_state_dict(torch.load(checkpoint,map_location="cuda",weights_only=True))
            logits = []
            with torch.no_grad():
                for lo in range(0,b-a,16):
                    hi = min(lo+16,b-a)
                    batch = x[lo:hi+length-1].unfold(0,length,1).permute(0,4,1,2,3).contiguous()
                    if mask:
                        batch[:,:,mask] = 0.
                    logits.append(net(batch)[0].cpu())
            probabilities = torch.cat(logits).sigmoid().numpy()
            for i,y in enumerate(truth):
                p = probabilities[:,i].reshape(y.shape)
                tp = int(y.sum())-np.searchsorted(np.sort(p[y]),cuts)
                fp = int((~y).sum())-np.searchsorted(np.sort(p[~y]),cuts)
                csi = tp/np.maximum(1,y.sum()+fp)
                key = (line,seed,variant,i+1)
                floor = int(heads[line,seed,"ref",i+1,"best"]["tp"])
                possible = [k for k in range(99) if tp[k]>=floor and tp[k]+fp[k]>0]
                choice = min(possible,key=lambda k: (fp[k]/(tp[k]+fp[k]),-csi[k],k))
                for mode,k in [("best",int(csi.argmax())),("matched",choice)]:
                    row = heads[key+(mode,)]
                    counts = [int(tp[k]),int(fp[k]),int(y.sum()-tp[k]),int((~y).sum()-fp[k])]
                    base.require(abs(float(row["threshold"])-(k+1)/100)<1e-7 and
                                 counts==[int(row[c]) for c in ("tp","fp","fn","tn")], f"复算不符 {key} {mode}")
                    if handoff:
                        locked = item["validation_only"][i]["max_csi" if mode=="best" else "matched"]
                        base.require(locked["threshold"] == float(row["threshold"]) and
                                     counts == [locked[c] for c in ("tp","fp","fn","tn")], "索引与表不符")
                checks += 1
            del net, logits
    archive.close()
    print("通过独立复算，逐头数",checks,"，扫描行数",total)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=base.ROOT/"results/issue25")
    parser.add_argument("--run",default="issue25")
    parser.add_argument("--baseline-only",action="store_true")
    args=parser.parse_args()
    try:
        base.require(args.run.isidentifier(), "运行名非法")
        if args.baseline_only:
            baseline(base.LOCAL/args.run)
        else:
            verify(args.out, base.LOCAL/args.run)
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        sys.exit(f"验收失败。{exc}")
