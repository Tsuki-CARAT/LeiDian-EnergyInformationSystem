"""Build an exploratory deployment index, independently replay all 34 heads, and
rehearse validation calibration only for the changed product."""
import torch
import numpy as np
from train_edge import PARENT, LINES, VAL, SEEDS, BATCH, base, digest, observed
from train_edge_joint import Joint, OUT as JOINT, CASES
from train_storm import Forecast
from edge_blend import BLEND
from report_edge import REVIEW, tsv
from validation_calibration import analyze
from score_precision import labels
from verify_storm import direct


def make_index():
    old = base.read(PARENT/"candidate_index.json")
    decisions = base.read(REVIEW/"decisions.json")["products"]
    index = dict(validation_only=True,test_evaluated=False,seed=2026,
                 source=old["source"],normalization=old["normalization"],
                 transform=old["transform"],history=4,products={})
    for line in LINES:
        item = old["products"][line]
        choice = decisions[line]
        base.require(choice["joint"]==choice["residual"]=="parent","需重新审查预案选择")
        uniform = choice["blend"]=="uniform"
        components = [dict(type="Forecast",weights=item["weights"],sha256=item["sha256"],
                           bias=item["bias"],bias_sha256=item["bias_sha256"])]
        if uniform:
            base.require(line=="3h_8","组合需重新核对")
            for c in CASES:
                folder = JOINT/line/"2026"/c
                rec = base.read(folder/"run.json")
                components.append(dict(type="Joint",case=c,weights=(folder/"model.pt").relative_to(
                                  base.ROOT).as_posix(),sha256=rec["sha256"],bias=None,bias_sha256=None))
        result = base.read(BLEND/f"{line}_2026_{choice['blend']}.json")
        base.require([c["sha256"] for c in components]==result["components"],"组件版本错误")
        index["products"][line] = dict(variant=item["variant"],mask_indices=item["mask_indices"],
                choice=choice["blend"],components=components,aggregation="float64 mean of float32 sigmoid",
                extra_input="train_edge.observed(counts, origins)" if uniform else None,
                heads=[{k:h[k] for k in ("head","window","best","matched","strict","brier","ece")}
                       for h in result["heads"]])
    return index


@torch.no_grad()
def replay(line,item,x,obs):
    masked = x.clone()
    masked[:,item["mask_indices"]] = 0.
    hist = masked.unfold(0,4,1).permute(0,4,1,2,3)
    preds = []
    for c in item["components"]:
        path = base.ROOT/c["weights"]
        base.require(digest(path)==c["sha256"],"权重摘要错误")
        extra = c["type"]=="Joint"
        net = Joint(line) if extra else Forecast(len(item["heads"]),item["variant"])
        net.load_state_dict(torch.load(path,map_location="cpu",weights_only=True))
        net.cuda().eval()
        bias = None
        if c["bias"]:
            bp = base.ROOT/c["bias"]
            base.require(digest(bp)==c["bias_sha256"],"空间偏置校验失败")
            bias = torch.from_numpy(np.load(bp)).cuda()
        scores = []
        for i,batch in enumerate(hist.split(BATCH)):
            if extra:
                z = net(batch.contiguous(),obs[i*BATCH:(i+1)*BATCH])[0]
            else:
                z = net(batch.contiguous())[0]
            scores.append((z if bias is None else z+bias).cpu())
        preds.append(torch.cat(scores).sigmoid().numpy())
    return np.mean(preds,axis=0,dtype=np.float64).astype(np.float32).transpose(1,0,2,3).reshape(
           len(item["heads"]),len(hist),4615)


def main():
    index = make_index()
    features,archive,source = base.load_inputs(base.LOCAL/"issue6_v2")
    base.require(index["source"]==source,"输入版本错误")
    vals = features[VAL[0]-3:VAL[1]].copy()
    np.log1p(vals[...,:8],out=vals[...,:8])
    stats = index["normalization"]
    x = (torch.from_numpy(vals).cuda()-torch.tensor(stats["mean"],device="cuda"))
    x = (x/torch.tensor(stats["std"],device="cuda")).permute(0,3,1,2).contiguous()
    torch.backends.cudnn.deterministic = True
    checks, rows = 0,[]
    with archive:
        counts = torch.as_tensor(archive["lightning_count"][:VAL[1]],device="cuda",dtype=torch.float32)
        obs = torch.cat([observed(counts,b) for b in torch.arange(*VAL,device="cuda").split(64)])
        for line,item in index["products"].items():
            _,ys = labels(archive,line)
            for seed in SEEDS if item["choice"]=="uniform" else (2026,):
                if seed!=2026:
                    import copy
                    item = copy.deepcopy(item)
                    versions = base.read(BLEND/f"{line}_{seed}_uniform.json")["components"]
                    for c,sha in zip(item["components"],versions):
                        c["weights"] = c["weights"].replace("2026","2027")
                        c["sha256"] = sha
                prob = replay(line,item,x,obs)
                ref = base.read(BLEND/f"{line}_{seed}_{item['choice']}.json")
                for h,(p,y) in enumerate(zip(prob,ys)):
                    truth = ref["heads"][h]
                    for k in ("best","matched","strict","exact"):
                        point = truth[k]
                        actual = direct(p,y,point["threshold"])
                        base.require(all(point[n]==v for n,v in actual.items()),f"复验失败 {line} {h} {k}")
                    base.require(abs(float(np.mean((p.astype(float)-y)**2))-truth["brier"])<1e-9,
                                 "Brier 复验不符")
                    checks += int(seed==2026)
                    if item["choice"]=="uniform":
                        w = base.read(PARENT/"candidate_index.json")["products"][line]["pos_weight"][h]
                        cal = analyze(p,y,w,False,"cuda")
                        base.save(REVIEW/f"calibration_{line}_{seed}_{h+1}.json",cal)
                        for part,methods in cal.items():
                            for method,r in methods.items():
                                rows.append(dict(line=line,seed=seed,head=h+1,part=part,method=method,
                                                 a=r["params"][0],b=r["params"][1],brier=r["brier"],
                                                 ece=r["ece"],**r["point"]))
    base.require(checks==34,"未覆盖全部交接头")
    base.save(REVIEW/"candidate_index.json",index)
    if rows:
        tsv(REVIEW/"calibration.tsv",rows)
        for block in ("full","transfer"):
            for name in ("raw","inverse","temperature","platt"):
                sub = [r for r in rows if r["method"]==name and r["part"]==block]
                print(block,name,*[round(float(np.mean([r[k] for r in sub])),7)
                      for k in ("brier","ece","CSI","POD","FAR","fp","fn")])
    print("Independently verified",checks,"heads")


if __name__=="__main__":
    main()
