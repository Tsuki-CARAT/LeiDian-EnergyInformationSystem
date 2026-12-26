"""Freeze an exploratory candidate index, replay from disk and stress-test threshold transfer."""
import numpy as np
import torch

from train_storm import (OLD, PREV, VARIANTS, base, root_dir, SEEDS, VAL, BATCH, Forecast,
                         MASKS, digest)
from train_followup import PR
from score_precision import model_path, labels
from precision_metrics import scan, points, metrics, mean_all
from score_storm import select
from report_storm import tsv


def manifest(root):
    settings = base.read(root/"settings.json")
    report = base.read(root/"summary.json")
    index = dict(seed=SEEDS[0], validation_only=True, test_evaluated=False,
                 basis="model_training", source=settings["source"], normalization=settings["normalization"],
                 transform="log1p first 8, standardize, zero mask, forward, add frozen bias if listed, sigmoid",
                 history=4, products={})
    for line, variant in VARIANTS.items():
        row = report["products"][line]
        base.require(select(row["pairs"])==row, "预案复核未通过")
        case = row["selected"]
        selected = base.read(root/f"{line}_{SEEDS[0]}_{case}.json")
        rec = selected["record"]
        src = PREV/OLD[line] if case=="previous" else root/case
        weights = model_path(src, variant, line, SEEDS[0])
        bias = root/"frozen_bias.npy" if rec.get("bias") else None
        index["products"][line] = dict(case=case, previous=OLD[line], variant=variant,
            epoch=rec["chosen"], weights=weights.relative_to(base.ROOT).as_posix(),
            sha256=rec["sha256"], pos_weight=rec["pos_weight"], mask_indices=rec["masked"],
            bias=bias.relative_to(base.ROOT).as_posix() if bias else None,
            bias_sha256=settings["frozen_sha256"] if bias else None,
            heads=[{k:h[k] for k in ("head","window","best","matched","strict","brier","ece")}
                   for h in selected["heads"]])
    return index


@torch.no_grad()
def replay(item, x):
    weights = base.ROOT/item["weights"]
    base.require(digest(weights)==item["sha256"], "模型校验失败")
    net = Forecast(len(item["heads"]), item["variant"]).cuda().eval()
    net.load_state_dict(torch.load(weights, map_location="cpu", weights_only=True))
    bias = None
    if item["bias"]:
        path = base.ROOT/item["bias"]
        base.require(digest(path)==item["bias_sha256"], "随附空间偏置变化")
        bias = torch.from_numpy(np.load(path)).cuda()
    data = x.clone()
    if item["mask_indices"]:
        data[:, item["mask_indices"]] = 0.
    batches = data.unfold(0, 4, 1).permute(0, 4, 1, 2, 3)
    scores = []
    for hist in batches.split(BATCH):
        z = net(hist.contiguous())[0]
        if bias is not None:
            z = z + bias
        scores.append(z.cpu())
    return torch.cat(scores).sigmoid().movedim(1, 0).reshape(len(item["heads"]), -1, 4615).numpy()


def direct(p, y, cut):
    alert = p>=np.float32(cut)
    tp = int((y & alert).sum())
    fp = int(alert.sum())-tp
    fn = int(y.sum())-tp
    return metrics(tp, fp, fn, y.size-tp-fp-fn, cut)


def transfer(p, y):
    # 120 origins for the cut, 95 omitted, 119 later origins. Labels cannot overlap.
    table, _ = scan(y[:120], p[:120])
    best = points(table)[0]
    return direct(p[215:], y[215:], best["threshold"])


def main():
    root = root_dir()
    index = manifest(root)
    features, archive, source = base.load_inputs(base.LOCAL/"issue6_v2")
    base.require(index["source"]==source, "数据版本变化")
    stats = index["normalization"]
    raw = features[VAL[0]-3:VAL[1]].copy()
    raw[..., :8] = np.log1p(raw[..., :8])
    x = ((torch.from_numpy(raw).cuda() - torch.tensor(stats["mean"], device="cuda")) /
         torch.tensor(stats["std"], device="cuda")).permute(0, 3, 1, 2).contiguous()
    rows = []
    checked = 0
    with archive:
        for line, item in index["products"].items():
            _, ys = labels(archive, line)
            for case in dict.fromkeys(("pr","previous",item["case"])):
                for seed in SEEDS:
                    record = base.read(root/f"{line}_{seed}_{case}.json")
                    rec = record["record"]
                    src = {"pr":PR, "previous":PREV/OLD[line]}.get(case, root/case)
                    path = model_path(src, item["variant"], line, seed)
                    test_item = dict(item, weights=path.relative_to(base.ROOT).as_posix(),
                                     sha256=rec["sha256"], mask_indices=MASKS.get(item["variant"],[]))
                    if not rec.get("bias"):
                        test_item["bias"] = None
                    handoff = case==item["case"] and seed==index["seed"]
                    ps = replay(item if handoff else test_item, x)
                    for i, (p,y) in enumerate(zip(ps,ys)):
                        ref = item["heads"][i] if handoff else record["heads"][i]
                        for mode in ("best", "matched", "strict"):
                            pt = ref[mode]
                            base.require(direct(p,y,pt["threshold"])==pt, "重载后混淆矩阵不一致")
                        checked += int(handoff)
                        rows.append(dict(line=line, case=case, seed=seed, head=i+1, **transfer(p,y)))
                block = [r for r in rows if r["line"]==line and r["case"]==case]
                print(line, case, {k:mean_all([r[k] for r in block]) for k in
                      ("CSI","POD","precision","fp","fn")}, "no alerts", sum(r["alerts"]==0 for r in block))
    base.require(checked==34, "入选头数不符")
    base.save(root/"candidate_index.json", index)
    tsv(root/"transfer.tsv",rows)
    print("Independently replayed", checked, "selected heads and", len(rows), "head/seed records")


if __name__=="__main__":
    main()
