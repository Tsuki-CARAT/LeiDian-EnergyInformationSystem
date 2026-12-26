"""#25 training. The unit of replication is one product and seed."""
import argparse
import importlib
import sys
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from risk_swin import RiskNet
from ablation_report import digest, SEEDS

base = importlib.import_module("02_train_model")
PLAN = base.ROOT / "results/issue25/plan.md"
BUDGETS = (4, 8, 16, 32)
SINGLE = ("bce", "focal", "tv", "quarter", "sample", "hist8", "no_met", "no_space", "context")
RUNS = tuple("e"+str(b) for b in BUDGETS) + SINGLE + ("combo",)
MASKS = {"no_met": list(range(9, 19)), "no_space": [5, 6, 7]}
TRAIN, VAL = (24, 1911), (2006, 2340)
BATCH = 16
DEVICE = "cuda"


class Forecast(RiskNet):
    def __init__(self, heads, variant):
        super().__init__(heads)
        self.spatial = None
        if variant == "hist8":
            self.stem[0] = nn.Conv3d(25, 16, (8, 2, 2), stride=(1, 2, 2))
        if variant in ("context", "combo"):
            self.spatial = nn.Sequential(nn.Conv2d(27, 24, 1), nn.GELU(), nn.Conv2d(24, heads, 1))

    def forward(self, x):
        z, c, p, load, aux = super().forward(x)
        if self.spatial is not None:
            last = x[:, -1, :9]
            scales = [F.avg_pool2d(last, k, 1, k//2, count_include_pad=False) for k in (7, 17, 33)]
            z = z + self.spatial(torch.cat(scales, dim=1))
        return z, c, p, load, aux


def history_size(variant):
    return 8 if variant == "hist8" else 4


def snapshot(x, variant, start, stop):
    offsets = torch.arange(1-history_size(variant), 1, device=x.device)
    idx = torch.arange(start, stop, device=x.device)[:, None] + offsets
    batch = x[(idx-TRAIN[0]).clamp_min(0)]
    if variant in MASKS:
        batch[:, :, MASKS[variant]] = 0.
    return batch


def standardize(features, stats, device):
    # Only the pre-validation history and the effective train/val features.
    values = base.transform(features[TRAIN[0]:VAL[1]], "log")
    x = torch.tensor(values, device=device)
    x.sub_(torch.tensor(stats["mean"], device=device)).div_(torch.tensor(stats["std"], device=device))
    return x.permute(0, 3, 1, 2).contiguous()


def prepare():
    base.require(torch.cuda.is_available(), "需要可用的 CUDA 训练环境")
    torch.set_num_threads(6)
    torch.backends.cudnn.deterministic = True
    features, archive, source = base.load_inputs(base.LOCAL/"issue6_v2")
    ref = base.read(base.ROOT/"results/ablation_summary.json")["fixed"]
    base.require(source == ref["source"] and base.training_ranges()["validation"] == VAL
                 and base.training_ranges()["train"] == TRAIN, "输入或时间切分与 #9 不符")
    train = base.transform(features[slice(*TRAIN)], "log")
    stats = dict(mean=train.mean((0, 1, 2), dtype=np.float64).tolist(),
                 std=train.std((0, 1, 2), dtype=np.float64).clip(1e-6).tolist())
    del train
    for seed in SEEDS:
        old = base.read(base.LOCAL/f"issue9_log_{seed}"/"config.json")
        base.require(old["normalization"] == stats, "标准化参数未复现")
    config = dict(source=source, normalization=stats, train=TRAIN, validation=VAL,
                  device=torch.cuda.get_device_name(), torch=str(torch.__version__),
                  cuda=torch.version.cuda, python=sys.version.split()[0], numpy=np.__version__,
                  plan=base.digest(PLAN), trainer=base.digest(Path(__file__)), batch=BATCH,
                  lr=.001, weight_decay=.01, min_delta=.0001, patience=4, test_evaluated=False)
    return standardize(features, stats, DEVICE), archive, config


def weight(rate, variant):
    ratio = (1-rate)/rate
    if variant in ("bce", "focal", "tv"):
        return torch.ones_like(rate)
    return ratio.pow(.25) if variant in ("quarter", "combo") else ratio.sqrt()


def loss(outputs, y, weights, variant, sampler=None):
    if variant not in ("focal", "tv", "sample"):
        return base.objective(outputs, y, weights)
    z, count, peak, _, aux = outputs
    truth = y[:, 0]
    bce = F.binary_cross_entropy_with_logits(z, truth, reduction="none", pos_weight=weights[:, None, None])
    if variant == "sample":
        binary = bce.mean()
        if sampler is not None:
            keep = (truth > 0) | (torch.rand(truth.shape, device=z.device, generator=sampler[0]) < .5)
            included = keep.sum()
            sampler[1].add_(included)
            binary = (bce*keep).sum()/included.clamp_min(1)
    elif variant == "focal":
        binary = ((.25+.5*truth)*(-torch.expm1(-bce)).square()*bce).mean()
    else:
        p = z.sigmoid()
        tp = (truth*p).sum((0, 2, 3))
        fp = ((1-truth)*p).sum((0, 2, 3))
        fn = (truth*(1-p)).sum((0, 2, 3))
        binary = .7*bce.mean()+.3*(1-(tp+1)/(tp+.7*fp+.3*fn+1)).mean()
    reg = (F.smooth_l1_loss(count, y[:, 1], reduction="none") +
           F.smooth_l1_loss(peak, y[:, 2], reduction="none"))
    return binary + .1*(reg*truth).sum()/truth.sum().clamp_min(1) + .01*aux


def stopping(scores, patience=4, delta=.0001):
    best, wait = float("inf"), 0
    for score in scores:
        if score < best-delta:
            best, wait = score, 0
        else:
            wait += 1
    return wait >= patience


def folder(root, variant, product, seed):
    return root/variant/f"{product}_{seed}"


def fit(root, variant, product, seed, x, train, val):
    caps = BUDGETS if variant == "budget" else (4,)
    names = [f"e{cap}" if variant == "budget" else variant for cap in caps]
    paths = [folder(root, name, product, seed) for name in names]
    if all((p/"run.json").exists() for p in paths):
        for p in paths:
            base.require(base.read(p/"run.json")["sha256"] == digest(p/"model.pt"), "权重文件改变")
        return
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    torch.cuda.synchronize()
    start = time.perf_counter()
    rate = train[:, 0].mean((0, 2, 3))
    weights = weight(rate, variant)
    model = Forecast(len(rate), variant).to(DEVICE)
    optimizer = torch.optim.AdamW(model.parameters(), lr=.001, weight_decay=.01)
    generator = torch.Generator(device=DEVICE).manual_seed(seed)
    curve, best = [], float("inf")
    positives = int(train[:, 0].sum(dtype=torch.int64))
    for epoch in range(1, max(caps)+1):
        model.train()
        total = torch.zeros((), device=DEVICE)
        sampler = (generator, torch.zeros((), dtype=torch.int64, device=DEVICE))
        for i in range(0, len(train), BATCH):
            j = min(i+BATCH, len(train))
            optimizer.zero_grad(set_to_none=True)
            pred = model(snapshot(x, variant, TRAIN[0]+i, TRAIN[0]+j))
            value = loss(pred, train[i:j], weights, variant, sampler)
            value.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
            optimizer.step()
            total += value.detach()*(j-i)
        model.eval()
        with torch.no_grad():
            v = torch.zeros((), device=DEVICE)
            for i in range(0, len(val), BATCH):
                j = min(i+BATCH, len(val))
                pred = model(snapshot(x, variant, VAL[0]+i, VAL[0]+j))
                v += loss(pred, val[i:j], weights, variant)*(j-i)
            score = float(v/len(val))
            base.require(np.isfinite(score), "验证损失非有限")
            if score < best:
                best, chosen = score, epoch
                state = {k: t.cpu().clone() for k, t in model.state_dict().items()}
        seen = int(sampler[1]) if variant == "sample" else train[:, 0].numel()
        curve.append(dict(epoch=epoch, train=float(total/len(train)), validation=score,
                          positives=positives, negatives=seen-positives, updates=(len(train)+BATCH-1)//BATCH,
                          seconds=time.perf_counter()-start, peak_mib=torch.cuda.max_memory_allocated()/2**20))
        stop = stopping([r["validation"] for r in curve])
        for name, cap, path in zip(names, caps, paths):
            if cap != epoch and not (stop and cap > epoch):
                continue
            path.mkdir(parents=True, exist_ok=True)
            torch.save(state, path/"model.pt")
            base.save(path/"run.json", dict(variant=name, product=product, seed=seed, cap=cap,
                      epochs=epoch, early_stop=epoch < cap, chosen=chosen, curve=curve,
                      parameters=sum(p.numel() for p in model.parameters()), history=history_size(name),
                      masked=MASKS.get(name, []), pos_weight=weights.tolist(), sha256=digest(path/"model.pt")))
            print(name, product, seed, epoch, chosen, round(best, 6), flush=True)
        if stop:
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="issue25")
    parser.add_argument("--combo", action="store_true", help="单项完成后单独执行组合")
    args = parser.parse_args()
    base.require(args.run.isidentifier(), "运行名非法")
    x, archive, config = prepare()
    root = base.LOCAL/args.run
    root.mkdir(exist_ok=True)
    meta = root/"settings.json"
    if meta.exists():
        import json
        base.require(base.read(meta) == json.loads(json.dumps(config)), "环境或脚本已变化，请指定新目录")
    else:
        base.save(meta, config)
    if args.combo:
        base.require(all((folder(root, v, p, s)/"run.json").exists()
                         for v in RUNS[:-1] for p in base.WINDOWS for s in SEEDS), "须先完成所有单项")
    with archive:
        for product in base.WINDOWS:
            train = base.targets(archive, product, *TRAIN).to(DEVICE)
            val = base.targets(archive, product, *VAL).to(DEVICE)
            for variant in (("combo",) if args.combo else ("budget", *SINGLE)):
                for seed in SEEDS:
                    fit(root, variant, product, seed, x, train, val)
            del train, val


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        sys.exit(f"专项训练中止。{error}")
