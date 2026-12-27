"""Fixed operating points only. Training and validation replay precede the test pass."""
import argparse
from pathlib import Path

import numpy as np
import torch

from issue10_freeze import (base, INPUT, OUT, LOCAL, METHODS, LINES, TRAIN, load_lock,
                            fingerprint, immutable, digest, verify_source, code_hash)
from issue10_calibration import apply, rank_stats, summarize, quality
from train_precision import Forecast, BATCH
from train_storm import causal_prior
from verify_storm import direct
from taskbook_split import training_ranges, BOUNDARIES

SCORES = base.ROOT/"results/metrics.json"
SPLITS = ("validation","train","test")
STUDY = "00ba739b0e51ef756f8010eb85082fa6dfe7f3f9105c09941d524d2a80212acc"


def checked_split(name, mask):
    a,b = training_ranges()[name]
    lo,hi = BOUNDARIES[name]
    base.require(a >= max(24,lo) and b-1+96 <= hi and mask.shape==(2784,)
                 and np.array_equal(np.flatnonzero(mask),np.arange(a,b)), "有效起报或时间边界异常")
    return a,b


def truth_for_head(packed, counts, start, stop, window):
    a,b = window
    truth = base.unpack_head(packed[start:stop]).astype(bool)
    rebuilt = np.zeros_like(truth)
    for offset in range(a,b):
        rebuilt |= counts[start+offset:stop+offset].reshape(stop-start, -1)>0
    base.require(np.array_equal(truth,rebuilt), "15 min 落雷场与目标窗口不一致")
    return truth


def operating_point(p, y, method, spec, rate):
    params = spec["params"]
    cut = spec["threshold"]
    base.require(p.shape==y.shape and y.dtype==bool and p.size>0 and 0 < cut < 1,
                 "固定阈值、概率或标签无效")
    q = apply(p,method,params)
    base.require(np.all((0<=q)&(q<=1)), "校准结果无效")
    point = direct(q,y,cut)
    # An independent contingency table includes the zero-alert and all-tied cases.
    alerts = q >= np.float32(cut)
    counts = np.bincount((2*y+alerts).ravel(),minlength=4)
    base.require(counts.tolist()==[point[k] for k in ("tn","fp","fn","tp")], "混淆矩阵不一致")
    stats = quality(q,y)
    br = stats["prevalence"]*(1-rate)**2 + (1-stats["prevalence"])*rate**2
    return dict(stats,point=point,rate_brier=br,bss=1-stats["brier"]/br if br else None,
                ap=rank_stats(q,y))


@torch.no_grad()
def predict(features, lock, line, split, counts):
    a,b = training_ranges()[split]
    spec = lock["products"][line]
    comp = spec["component"]
    net = Forecast(len(spec["heads"]),spec["variant"])
    net.load_state_dict(torch.load(base.ROOT/comp["weights"],map_location="cpu",weights_only=True))
    net.cuda().eval()
    base.require(sum(p.numel() for p in net.parameters())==spec["parameters"], "参数量不一致")
    bias = None
    if comp["bias"]:
        bias = torch.from_numpy(np.load(base.ROOT/comp["bias"])).cuda()
        if split=="train":
            # Use the origin's historical prior, never the future end-of-training map.
            prior = causal_prior(counts[:TRAIN[1]], TRAIN[1])
            base.require(np.array_equal(prior[-1],bias.cpu().numpy()), "训练偏置复算失败")
            bias = torch.from_numpy(prior[a:b]).cuda()
    start = max(TRAIN[0],a-3)
    vals = base.transform(features[start:b],"log")
    stats = lock["normalization"]
    x = torch.from_numpy(vals).cuda()
    x.sub_(x.new_tensor(stats["mean"])).div_(x.new_tensor(stats["std"]))
    x,offset = x.permute(0,3,1,2).contiguous(),a-start
    x[:,spec["mask_indices"]] = 0.
    preds = []
    for i in range(0,b-a,BATCH):
        j = min(i+BATCH,b-a)
        z = net(base.history((x,offset),i,j).contiguous())[0]
        if bias is not None:
            z = z+(bias[i:j] if split=="train" else bias)
        preds.append(z.cpu())
    return torch.cat(preds).sigmoid().movedim(1,0).reshape(len(spec["heads"]),b-a,4615).numpy()


def evaluate_split(lock, index, features, archive, split):
    a,b = training_ranges()[split]
    counts = archive["lightning_count"][:b+95]
    results = {}
    for line in LINES:
        item = lock["products"][line]
        params = index["products"][line]
        packed = archive[base.PRODUCT_ARRAYS[line][0]]
        forecasts = predict(features,lock,line,split,counts)
        ref = None
        if split=="validation":
            path = OUT/f"{line}.json"
            base.require(digest(path)==item["validation_sha256"], "验证对照已改变")
            ref = base.read(path)["heads"]
        heads = []
        for i,(h,c,p) in enumerate(zip(item["heads"],params["heads"],forecasts,strict=True)):
            base.require(h["head"]==i+1==c["head"] and h["window"]==c["window"]
                         ==list(base.WINDOWS[line][i]), "预测头错位")
            y = truth_for_head(packed[i],counts,a,b,h["window"])
            if split=="train":
                base.require(h["train_rate"]==float(y.mean()), "训练基率不符")
            scores = {}
            for m in METHODS:
                frozen = c["methods"][m]
                meta = h["methods"][m]
                base.require(frozen["threshold"]==meta["threshold"] and
                             fingerprint(frozen["params"])==meta["parameter_sha256"], "冻结参数错位")
                r = operating_point(p,y,m,frozen,h["train_rate"])
                if ref is not None:
                    old = ref[i]["full"][m]
                    base.require(all(v==old[k] for k,v in r.items()),f"验证回放不符 {line} {i+1} {m}")
                scores[m] = r
            heads.append(dict(head=i+1,window=h["window"],methods=scores))
        del forecasts,p
        means = {m:summarize([h["methods"][m] for h in heads]) for m in METHODS}
        results[line] = dict(version=item["version"],method=item["method"],heads=heads,summary=means)
        print(split,line,len(heads),"heads checked",flush=True)
    return results


def run(final):
    lock,index = load_lock()
    base.require(lock["freeze_id"]==STUDY,"版本未经冻结")
    verify_source()
    # Match phase-one CPU sigmoid chunk boundaries, including the float32 tail.
    torch.set_num_threads(24)
    torch.backends.cudnn.deterministic = True
    data = dict(freeze_id=STUDY,source=lock["source"],split=lock["split"],domain=lock["domain"],
                threshold_source="validation, per head and method, maximum CSI, lower cut on ties",
                aggregation="unweighted macro mean of heads; undefined rates remain null",
                calibration_bins="10 equal widths, left closed, final bin includes 1",
                versions=lock["versions"],scorer=code_hash(Path(__file__).name),
                device=torch.cuda.get_device_name(),cpu_threads=torch.get_num_threads(),splits={})
    features,archive,source = base.load_inputs(INPUT)
    base.require(source==lock["source"], "数据版本错误")
    with archive,np.load(INPUT/"origins.npz") as masks:
        for split in SPLITS:
            if split=="test" and not final:
                break
            checked_split(split,masks[split])
            data["splits"][split] = evaluate_split(lock,index,features,archive,split)
    if final:
        import json
        immutable(SCORES,(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+"\n").encode("utf8"))
        print("Fixed evaluation complete", SCORES.name)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--final",action="store_true",help="Include the fixed test pass after validation replay")
    run(parser.parse_args().final)
