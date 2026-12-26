"""Independent follow-up to PR 27. Only train/validation, no handoff changes."""
import argparse
import json
import time
from pathlib import Path

import torch

from score_precision import verify_source
from train_precision import (base, prepare, folder, Forecast, MASKS, BATCH, TRAIN, VAL,
                             SEEDS, snapshot, weight, stopping, digest)

PLAN = base.ROOT / "experiments/precision_followup/plan.md"
PR = base.LOCAL / "issue25"
VARIANTS = {"1h_24": "combo", "3h_8": "no_met", "1h_3h": "no_met"}
CASES = ("long", "spread", "both")


def batch_order(n, spread):
    indices = torch.arange(n)
    if not spread:
        return indices
    steps = (n + BATCH - 1) // BATCH
    grid = torch.arange(steps * BATCH).view(BATCH, steps).T
    return grid[grid < n]


def snapshots(x, indices, variant):
    # Gather 4 adjacent snapshots from the original timeline, before any batching.
    offsets = torch.arange(-3, 1, device=x.device)
    batch = x[(indices[:, None] + offsets).clamp_min(0)]
    if variant in MASKS:
        batch[:, :, MASKS[variant]] = 0.
    return batch


def fit(root, line, seed, x, train, val, spread):
    variant = VARIANTS[line]
    caps = {"spread": 4, "both": 12} if spread else {"long": 12}
    paths = {case: folder(root/case, variant, line, seed) for case in caps}
    if all((path/"run.json").exists() for path in paths.values()):
        for path in paths.values():
            base.require(digest(path/"model.pt") == base.read(path/"run.json")["sha256"], "权重变化")
        return
    old = base.read(folder(PR, variant, line, seed)/"run.json")
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    torch.cuda.synchronize()
    start = time.perf_counter()
    weights = weight(train[:, 0].mean((0, 2, 3)), variant)
    base.require(weights.tolist() == old["pos_weight"], "类别权重变化")
    model = Forecast(len(weights), variant).cuda()
    optimizer = torch.optim.AdamW(model.parameters(), lr=.001, weight_decay=.01)
    order = batch_order(len(train), spread).cuda()
    best, curve = float("inf"), []
    positives = int(train[:, 0].sum(dtype=torch.int64))
    for epoch in range(1, 13):
        model.train()
        total = torch.zeros((), device="cuda")
        for indices in order.split(BATCH):
            optimizer.zero_grad(set_to_none=True)
            pred = model(snapshots(x, indices, variant))
            value = base.objective(pred, train[indices], weights)
            value.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1., error_if_nonfinite=True)
            optimizer.step()
            total += value.detach() * len(indices)
        model.eval()
        with torch.no_grad():
            v = torch.zeros_like(total)
            for i in range(0, len(val), BATCH):
                j = min(i+BATCH, len(val))
                pred = model(snapshot(x, variant, VAL[0]+i, VAL[0]+j))
                v += base.objective(pred, val[i:j], weights) * (j-i)
            score = float(v/len(val))
            base.require(0 <= score < float("inf"), "验证损失无效")
            if score < best:
                best, chosen = score, epoch
                state = {k: t.cpu().clone() for k, t in model.state_dict().items()}
        curve.append(dict(epoch=epoch, train=float(total/len(train)), validation=score,
                          updates=len(order.split(BATCH)), positives=positives,
                          negatives=train[:, 0].numel()-positives,
                          seconds=time.perf_counter()-start, peak_mib=torch.cuda.max_memory_allocated()/2**20))
        if not spread and epoch <= 4:
            base.require(abs(score-old["curve"][epoch-1]["validation"]) < 1e-6,
                         f"前四轮未复现 {line} {seed} {epoch} {score}")
        stop = stopping([r["validation"] for r in curve])
        for case, cap in caps.items():
            if epoch != cap and not (stop and epoch < cap):
                continue
            path = paths[case]
            path.mkdir(parents=True, exist_ok=True)
            torch.save(state, path/"model.pt")
            base.save(path/"run.json", dict(case=case, variant=variant, product=line, seed=seed,
                      cap=cap, epochs=epoch, early_stop=epoch < cap, chosen=chosen, curve=curve,
                      parameters=sum(p.numel() for p in model.parameters()), history=4,
                      masked=MASKS.get(variant, []), pos_weight=weights.tolist(), sha256=digest(path/"model.pt")))
            print(case, line, seed, epoch, chosen, round(best, 6), flush=True)
        if stop:
            break


def run_folder():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="pr27_followup")
    name = parser.parse_args().run
    base.require(name.isidentifier() and name.startswith("pr27_"), "运行名应以 pr27_ 开头")
    return base.LOCAL/name


def inputs(root, create=False):
    verify_source()
    x, archive, cfg = prepare()
    cfg = json.loads(json.dumps(cfg))
    base.require(cfg == base.read(PR/"settings.json"), "#25 原环境或脚本变化")
    cfg.update(followup_plan=digest(PLAN), followup_code=digest(Path(__file__)), variants=VARIANTS,
               seeds=SEEDS, cases={"long": 12, "spread": 4, "both": 12}, parent="b5791da")
    path = root/"settings.json"
    if create and not root.exists():
        root.mkdir()
        base.save(path, cfg)
    base.require(base.read(path) == json.loads(json.dumps(cfg)), "预案或代码变化，请换新运行名")
    return x, archive


def main():
    root = run_folder()
    x, archive = inputs(root, create=True)
    with archive:
        for line in base.WINDOWS:
            train = base.targets(archive, line, *TRAIN).cuda()
            val = base.targets(archive, line, *VAL).cuda()
            for spread in (False, True):
                for seed in SEEDS:
                    fit(root, line, seed, x, train, val, spread)
            del train, val


if __name__ == "__main__":
    main()
