"""Compact 2 km Swin V2 with one dense FFN and one local top-2 MoE."""
import math

import torch
from torch import nn
from torch.nn import functional as F


def windows(x):
    b, h, w, c = x.shape
    return x.reshape(b, h//6, 6, w//6, 6, c).transpose(2, 3).reshape(-1, 36, c)


def attention_mask(shift):
    # Labels are noncyclic window indices in the original (unrolled) grid.
    r, c = torch.meshgrid(torch.arange(18), torch.arange(18), indexing="ij")
    keys = (r-shift)//6 * 10 + (c-shift)//6
    valid = r < 17  # last 4x4 patch row is entirely padding
    def roll(a):
        return windows(torch.roll(a, (-shift, -shift), (0, 1))[None, :, :, None]).squeeze(-1)
    k, v = roll(keys), roll(valid)
    return (k[:, :, None] != k[:, None, :]) | ~v[:, None, :]


class WindowAttention(nn.Module):
    def __init__(self, shift):
        super().__init__()
        self.shift = shift
        self.qkv = nn.Linear(32, 96)
        self.out = nn.Linear(32, 32)
        self.scale = nn.Parameter(torch.full((4, 1, 1), math.log(10.)))
        self.bias = nn.Sequential(nn.Linear(2, 32), nn.ReLU(), nn.Linear(32, 4, bias=False))
        coords = torch.cartesian_prod(torch.arange(6), torch.arange(6)).float()
        delta = (coords[:, None] - coords[None, :]) * (8/5)
        self.register_buffer("rel", delta.sign() * torch.log2(1 + delta.abs()) / 3)
        self.register_buffer("mask", attention_mask(shift))

    def forward(self, x):
        s, b = self.shift, x.shape[0]
        tokens = windows(torch.roll(x, (-s, -s), (1, 2)))
        q, k, v = self.qkv(tokens).reshape(-1, 36, 3, 4, 8).permute(2, 0, 3, 1, 4)
        sim = F.normalize(q, dim=-1) @ F.normalize(k, dim=-1).transpose(-1, -2)
        bias = 16 * self.bias(self.rel).sigmoid().permute(2, 0, 1)
        logits = sim * self.scale.clamp(max=math.log(100.)).exp() + bias
        masked = logits.view(b, 9, 4, 36, 36).masked_fill(self.mask[:, None], -torch.inf)
        attended = masked.reshape_as(logits).softmax(-1) @ v
        out = self.out(attended.transpose(1, 2).reshape(-1, 36, 32))
        grid = out.reshape(b, 3, 3, 6, 6, 32).transpose(2, 3).reshape(b, 18, 18, 32)
        return torch.roll(grid, (s, s), (1, 2))


def ffn():
    return nn.Sequential(nn.Linear(32, 64), nn.GELU(), nn.Linear(64, 32))


class TopTwo(nn.Module):
    def __init__(self):
        super().__init__()
        self.router = nn.Linear(32, 4)
        self.experts = nn.ModuleList(ffn() for _ in range(4))

    def route(self, x):
        p = self.router(x).softmax(-1)
        w, idx = p.topk(2, dim=-1)
        gates = torch.zeros_like(p).scatter(-1, idx, w / w.sum(-1, keepdim=True))
        load = (gates > 0).float().mean((0, 1, 2)) / 2
        return gates, load, 4 * (load * p.mean((0, 1, 2))).sum()

    def forward(self, x):
        gates, load, aux = self.route(x)
        values = torch.stack([e(x) for e in self.experts], dim=-2)
        return (values * gates.unsqueeze(-1)).sum(-2), load, aux


class RiskNet(nn.Module):
    def __init__(self, heads, dense=False):
        super().__init__()
        self.stem = nn.Sequential(nn.Conv3d(25, 16, (4, 2, 2), stride=(1, 2, 2)),
                                  nn.GELU())
        self.merge = nn.Sequential(nn.PixelUnshuffle(2), nn.Conv2d(64, 32, 1))
        self.attn = nn.ModuleList(WindowAttention(s) for s in (0, 3))
        self.norm = nn.ModuleList(nn.LayerNorm(32) for _ in range(4))
        self.dense, self.moe = ffn(), TopTwo()
        self.up = nn.Sequential(nn.Conv2d(32, 16*16, 1), nn.PixelShuffle(4))
        self.skip = nn.Conv2d(50, 16, 1)
        self.decoder = nn.Sequential(nn.GELU(), nn.Conv2d(16, 3*heads, 1))

        if dense:
            # Initialize after shared layers so paired runs start identically.
            self.moe = ffn()

    def forward(self, history):
        # B,T,C,H,W. Each snapshot is itself strictly causal at its origin.
        x = F.pad(history, (0, 1, 0, 7))
        z = self.merge(self.stem(x.transpose(1, 2)).squeeze(2)).permute(0, 2, 3, 1)
        z = z + self.norm[0](self.attn[0](z))
        z = z + self.norm[1](self.dense(z))
        z = z + self.norm[2](self.attn[1](z))
        if isinstance(self.moe, TopTwo):
            mixture, load, aux = self.moe(z[:, :17])
        else:
            mixture = self.moe(z[:, :17])
            load, aux = z.new_empty(0), z.new_zeros(())
        z = z + F.pad(self.norm[3](mixture), (0, 0, 0, 0, 0, 1))
        skip = self.skip(torch.cat((x[:, -1], x.mean(1)), dim=1))
        grid = self.decoder(self.up(z.permute(0, 3, 1, 2)) + skip)
        logits, count, peak = grid[:, :, :65, :71].chunk(3, dim=1)
        return logits, F.softplus(count), F.softplus(peak), load, aux
