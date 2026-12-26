"""Forecast correction on causal sub-frame observations. No test origins."""
import csv
from datetime import datetime
from pathlib import Path
import time

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F

from train_edge import (PARENT, LINES, VAL, TRAIN, BATCH, NTRAIN, SEEDS, base,
                        digest, batch_order, stopping, frame_weights, load_data)
from motion_probe import logits
from train_edge_joint import approx_ap

PLAN = base.ROOT/"experiments/far_reduction/plan.md"
OUT = base.LOCAL/"far_subframe_v2"
CASES = ("coarse", "fine", "spatial", "quiet")
GRID = 65*71


def split_events(rows, stop):
    """Only sorted events before stop*15 min; frame t is never input for origin t."""
    counts = np.zeros((stop, 4, GRID), np.int32)
    start = datetime(2026, 6, 1)
    for row in rows:
        elapsed = (datetime.fromisoformat(row["time"])-start).total_seconds()
        if elapsed >= stop*900:
            break
        if int(row["in_grid"]) == 0:
            continue
        t, sub = divmod(int(elapsed//300), 3)
        cell = int(row["cell_id"])
        base.require(elapsed >= 0 and 0 <= cell < GRID and
                     cell == int(row["row"])*71 + int(row["col"]), "事件坐标或时间错误")
        counts[t, sub, cell] += 1
        if float(row["current_ka"]) > 0:
            counts[t, 3, cell] += 1
    return counts.reshape(stop, 4, 65, 71)


def density(x, k):
    return (100*F.avg_pool2d(x, k, 1, k//2, count_include_pad=False)).log1p()


def history(events, ids, coarse):
    """Recent five-minute counts, polarity and active cells on several scales."""
    recent = events[ids-1]
    parts = recent[:, :3]
    if coarse:
        parts = parts.mean(1, keepdim=True).expand_as(parts)
    positive = recent[:, 3:4]
    polarity = torch.cat((positive, recent[:, :3].sum(1, keepdim=True)-positive), 1)
    past = events[ids[:, None]-torch.arange(1, 13, device=ids.device), :3].sum(2)
    activity = (past > 0).float()
    context = torch.stack((activity[:, 0], activity[:, 1], activity[:, 2:4].mean(1),
                           activity[:, 4:12].mean(1)), 1)
    bands = torch.cat(((parts > 0).float(), (polarity > 0).float(), context), 1)
    return torch.cat((parts.log1p(), polarity.log1p(), *(density(bands, k) for k in (3, 9, 21))), 1)


class Correction(nn.Module):
    def __init__(self, heads):
        super().__init__()
        self.detail = nn.Sequential(nn.Conv2d(57, 24, 1), nn.SiLU(),
                                    nn.Conv2d(24, 16, 3, padding=1), nn.SiLU(),
                                    nn.Conv2d(16, heads, 1))
        nn.init.zeros_(self.detail[-1].weight)
        nn.init.zeros_(self.detail[-1].bias)

    def forward(self, features, z):
        return z + self.detail(features)


def spatial_cost(logits, y):
    hits = y.sum((-2, -1))
    mass = F.log_softmax(logits.flatten(2), dim=2)
    cost = -(mass*y.flatten(2)).sum(2)/hits.clamp_min(1)
    return cost.sum()/(hits > 0).sum().clamp_min(1)


def prepare():
    x, archive, prior = load_data(PARENT)
    old = base.read(PARENT/"summary.json")["products"]
    cfg = dict(parent={line:old[line]["selected"] for line in LINES},
               settings=digest(PARENT/"settings.json"), plan=digest(PLAN), trainer=digest(Path(__file__)),
               seeds=list(SEEDS), cases=list(CASES), train=list(TRAIN), validation=list(VAL),
               torch=str(torch.__version__), device=torch.cuda.get_device_name(),
               cuda=torch.version.cuda, test_evaluated=False, batch=BATCH, lr=.001, epochs=12,
               patience=4, spatial=.05, quiet_scale=8, columns=base.read(PARENT/"settings.json")["source"])
    if not OUT.exists():
        OUT.mkdir()
        base.save(OUT/"config.json", cfg)
    base.require(cfg == base.read(OUT/"config.json"), "实验版本已改变，请使用新的输出目录")
    with (base.ROOT.parent/"02_原始数据/lightning_points_202606.csv").open(encoding="utf-8-sig") as f:
        events = split_events(csv.DictReader(f), VAL[1]-1)
    base.require(np.array_equal(events[:, :3].sum(1), archive["lightning_count"][:VAL[1]-1]),
                 "5分钟与15分钟逐格对账失败")
    ids = torch.cat([torch.arange(*s, device=x.device) for s in (TRAIN, VAL)])
    events = torch.as_tensor(events, device=x.device, dtype=torch.float32)
    activity = (events[ids[:NTRAIN]-1, :3].sum(1)>0).sum((1, 2)).float()
    scale = (1+activity/8).rsqrt()
    fields = {}
    for coarse in (True, False):
        fields[coarse] = torch.cat([
            torch.cat((x[i-TRAIN[0]].clamp(-8, 8), history(events, i, coarse)), 1)
            for i in ids.split(64)]).contiguous(memory_format=torch.channels_last)
    return x, archive, cfg, fields, scale/scale.mean(), prior


def get_line(archive, line):
    packed = archive[base.PRODUCT_ARRAYS[line][0]]
    return torch.cat([torch.as_tensor(base.unpack_head(packed[:,slice(*s)]), device="cuda",
                       dtype=torch.float32).transpose(0,1).reshape(-1,len(base.WINDOWS[line]),65,71)
                      for s in (TRAIN, VAL)])


@torch.no_grad()
def evaluate(net, f, z):
    net.eval()
    return torch.cat([net(a, b) for a, b in zip(f[NTRAIN:].split(BATCH), z[NTRAIN:].split(BATCH),
                                                  strict=True)])


def fit(data, case, line, seed, fields, scale):
    z, y, rec = data
    dest = OUT/line/str(seed)/case
    if (dest/"run.json").exists():
        r = base.read(dest/"run.json")
        base.require(digest(dest/"model.pt") == r["sha256"] and r["parent"] == rec["sha256"],
                     "已有权重校验失败")
        return
    f = fields[case == "coarse"]
    torch.manual_seed(seed)
    torch.cuda.reset_peak_memory_stats()
    start = time.perf_counter()
    pos = z.new_tensor(rec["pos_weight"])[:,None,None]
    net = Correction(y.size(1)).to(device=z.device, memory_format=torch.channels_last)
    opt = torch.optim.AdamW(net.parameters(), lr=.001, weight_decay=.01)
    w = frame_weights(y[:NTRAIN]) if line == "3h_8" else y.new_ones((NTRAIN,1))
    if case == "quiet":
        w = w*scale[:,None]
    order = batch_order(NTRAIN, True).cuda().split(BATCH)
    best, curve = -1, []
    for epoch in range(13):
        total = z.new_zeros(())
        if epoch:
            net.train()
            for ids in order:
                opt.zero_grad(set_to_none=True)
                a = net(f[ids].contiguous(memory_format=torch.channels_last), z[ids])
                cls = F.binary_cross_entropy_with_logits(a, y[ids], pos_weight=pos, reduction="none")
                loss = (cls.mean((-1,-2))*w[ids]).mean()
                if case == "spatial":
                    loss = loss + .05*spatial_cost(a, y[ids])
                loss.backward()
                torch.nn.utils.clip_grad_norm_(net.parameters(), 1., error_if_nonfinite=True)
                opt.step()
                total += loss.detach()*len(ids)
        pred = evaluate(net, f, z)
        ap = float(approx_ap(pred, y[NTRAIN:]))
        val = float(F.binary_cross_entropy_with_logits(pred, y[NTRAIN:], pos_weight=pos))
        base.require(0 <= ap <= 1 and np.isfinite(val), "非有限验证值")
        if ap > best:
            best, chosen = ap, epoch
            state = {k:v.detach().cpu().clone() for k,v in net.state_dict().items()}
        curve.append(dict(epoch=epoch, ap=ap, train=float(total)/NTRAIN if epoch else None,
                          validation=val, seconds=time.perf_counter()-start))
        if stopping([-r["ap"] for r in curve], patience=4, delta=.00001):
            break
    dest.mkdir(exist_ok=True, parents=True)
    torch.save(state, dest/"model.pt")
    base.save(dest/"run.json", dict(line=line, seed=seed, case=case, parent=rec["sha256"],
              chosen=chosen, curve=curve, seconds=curve[-1]["seconds"], pos_weight=rec["pos_weight"],
              peak_mib=torch.cuda.max_memory_allocated()/2**20, updates=len(order)*epoch,
              parameters=sum(p.numel() for p in net.parameters()), sha256=digest(dest/"model.pt")))
    print(line, seed, case, chosen, f"{curve[0]['ap']:.6f} -> {best:.6f}", round(curve[-1]["seconds"],1),
          flush=True)


def main():
    x, archive, cfg, fields, scale, prior = prepare()
    print("5min counts verified. Training...", flush=True)
    with archive:
        for line in LINES:
            y = get_line(archive, line)
            for seed in SEEDS:
                pair = [logits(x, line, seed, cfg["parent"][line], bounds) for bounds in (TRAIN,VAL)]
                z = torch.cat([p for p, _ in pair])
                rec = pair[0][1]
                # The parent replay helper uses the validation bias even on train.
                # Restore the strictly causal maps used by train_storm for training.
                if rec.get("bias"):
                    z[:NTRAIN] += prior[slice(*TRAIN)] - prior[-1]
                del pair
                for case in CASES:
                    fit((z,y,rec), case, line, seed, fields, scale)
                del z
            del y


if __name__ == "__main__":
    main()
