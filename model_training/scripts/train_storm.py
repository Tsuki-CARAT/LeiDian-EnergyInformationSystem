"""Time-causal spatial prior and storm-balanced loss, train/validation only."""
import argparse
import time
from pathlib import Path

import numpy as np
import torch
from torch.nn import functional as F

from train_followup import (base, VARIANTS, SEEDS, inputs, batch_order, snapshots,
                            BATCH, VAL, TRAIN, Forecast, weight, stopping, digest, folder, MASKS)

PREV = base.LOCAL/"pr27_followup"
OLD = {"1h_24": "both", "3h_8": "long", "1h_3h": "long"}
CASES = ("prior", "balance", "joint")
PLAN = base.ROOT/"experiments/storm_balance/plan.md"


def root_dir():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="storm_v1")
    name = parser.parse_args().run
    base.require(name.isidentifier() and name.startswith("storm_"), "运行名须以 storm_ 开头")
    return base.LOCAL/name


def causal_prior(counts, cutoff):
    """Result[t] only uses frames strictly before t. Last map is frozen."""
    if not 0 < cutoff <= len(counts):
        raise ValueError("历史截止帧无效")
    active = (counts[:cutoff] > 0).reshape(cutoff, -1)
    total = active.sum(1, keepdims=True)
    shares = active / np.maximum(total, 1)
    scale = (200 + active.shape[1]*shares.cumsum(0)) / (200 + (total>0).cumsum(0))
    maps = np.zeros((cutoff+1, 1, *counts.shape[1:]), np.float32)
    maps[1:, 0] = np.log(scale.clip(.15, 6.)).reshape((cutoff, *counts.shape[1:]))
    return maps


def frame_weights(y):
    w = (1 + y.sum((-1, -2))/32).rsqrt()
    return w/w.mean(0, keepdim=True)


def forward(model, batch, bias=None):
    logits, *others = model(batch)
    return (logits if bias is None else logits+bias, *others)


def objective(out, y, pos, factors):
    if factors is None:
        return base.objective(out, y, pos)
    logits, count, peak, _, aux = out
    truth = y[:, 0]
    bce = F.binary_cross_entropy_with_logits(logits, truth, pos_weight=pos[:, None, None],
                                             reduction="none")
    reg = (F.smooth_l1_loss(count, y[:, 1], reduction="none") +
           F.smooth_l1_loss(peak, y[:, 2], reduction="none"))
    return ((bce.mean((-1, -2))*factors).mean() +
            .1*(reg*truth).sum()/truth.sum().clamp_min(1) + .01*aux)


def load_data(root, create=False):
    x, archive = inputs(PREV)
    settings = base.read(PREV/"settings.json")
    prior = causal_prior(archive["lightning_count"], TRAIN[1])
    settings.update(storm_plan=digest(PLAN), storm_trainer=digest(Path(__file__)),
                    parent_summary=digest(PREV/"summary.json"), previous=OLD, cases=list(CASES),
                    prior_cutoff=TRAIN[1], smoothing=200, clip=[.15, 6], activity_scale=32,
                    cap=12, spread_line="1h_24")
    prev = base.read(PREV/"summary.json")["products"]
    base.require(all(prev[k]["candidate"] == v for k, v in OLD.items()), "上轮选择不符")
    if create and not root.exists():
        root.mkdir()
        np.save(root/"frozen_bias.npy", prior[-1])
        settings["frozen_sha256"] = digest(root/"frozen_bias.npy")
        base.save(root/"settings.json", settings)
    settings["frozen_sha256"] = digest(root/"frozen_bias.npy")
    base.require(base.read(root/"settings.json") == settings and
                 np.array_equal(np.load(root/"frozen_bias.npy"), prior[-1]), "运行配置或偏置变化")
    return x, archive, torch.from_numpy(prior).cuda()


def fit(root, line, seed, case, x, train, val, prior):
    variant = VARIANTS[line]
    path = folder(root/case, variant, line, seed)
    if (path/"run.json").exists():
        rec = base.read(path/"run.json")
        base.require(rec["sha256"] == digest(path/"model.pt") and rec["case"] == case,
                     "已有运行不符")
        return
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    torch.cuda.synchronize()
    start = time.perf_counter()
    pos = weight(train[:, 0].mean((0, 2, 3)), variant)
    old = base.read(folder(PREV/OLD[line], variant, line, seed)/"run.json")
    base.require(pos.tolist() == old["pos_weight"], "正类权重变化")
    model = Forecast(len(pos), variant).cuda()
    optimizer = torch.optim.AdamW(model.parameters(), lr=.001, weight_decay=.01)
    order = batch_order(len(train), OLD[line] == "both").cuda().split(BATCH)
    factors = frame_weights(train[:, 0]) if case in ("balance", "joint") else None
    spatial = case in ("prior", "joint")
    best, curve = float("inf"), []
    for epoch in range(1, 13):
        total = torch.zeros((), device="cuda")
        model.train()
        for ids in order:
            optimizer.zero_grad(set_to_none=True)
            batch = snapshots(x, ids, variant)
            out = forward(model, batch, prior[TRAIN[0]+ids] if spatial else None)
            loss = objective(out, train[ids], pos, None if factors is None else factors[ids])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
            optimizer.step()
            total += loss.detach()*len(ids)
        model.eval()
        with torch.no_grad():
            value = torch.zeros_like(total)
            for i in range(0, len(val), BATCH):
                j = min(i+BATCH, len(val))
                idx = torch.arange(i, j, device="cuda") + VAL[0]-TRAIN[0]
                batch = snapshots(x, idx, variant)
                pred = forward(model, batch, prior[-1] if spatial else None)
                value += base.objective(pred, val[i:j], pos)*(j-i)
            score = float(value/len(val))
            base.require(np.isfinite(score), "验证损失异常")
            if score < best:
                best, chosen = score, epoch
                state = {k:t.cpu().clone() for k,t in model.state_dict().items()}
        curve.append(dict(epoch=epoch, train=float(total/len(train)), validation=score,
                          updates=len(order), seconds=time.perf_counter()-start,
                          peak_mib=torch.cuda.max_memory_allocated()/2**20))
        if stopping([r["validation"] for r in curve]):
            break
    path.mkdir(parents=True, exist_ok=True)
    torch.save(state, path/"model.pt")
    base.save(path/"run.json", dict(case=case, variant=variant, product=line, seed=seed,
              cap=12, epochs=epoch, chosen=chosen, early_stop=epoch<12, curve=curve,
              parameters=sum(p.numel() for p in model.parameters()), history=4,
              masked=MASKS.get(variant, []), pos_weight=pos.tolist(), sha256=digest(path/"model.pt"),
              bias="frozen_bias.npy" if spatial else None,
              weight_range=None if factors is None else [float(factors.min()), float(factors.max())]))
    print(line, case, seed, epoch, chosen, round(best, 6), flush=True)


def main():
    root = root_dir()
    x, archive, prior = load_data(root, create=True)
    with archive:
        for line in VARIANTS:
            train, val = [base.targets(archive, line, *bounds).cuda() for bounds in (TRAIN, VAL)]
            for case in CASES:
                for seed in SEEDS:
                    fit(root, line, seed, case, x, train, val, prior)
            del train, val


if __name__ == "__main__":
    main()
