"""Run the paired #9 experiment. No test split is evaluated."""
import argparse
import importlib
import platform
import sys

import numpy as np
import torch

from risk_swin import RiskNet, attention_mask, windows
from ablation_report import digest, SEEDS, VARIANTS

base = importlib.import_module("02_train_model")
LOG_COLUMNS = ["count_15m", "count_60m", "count_180m", "count_360m",
               "max_abs_ka", "box3", "box5", "disk10km"]


def probe(device):
    torch.manual_seed(SEEDS[0])
    model = RiskNet(2).to(device)
    x = torch.randn(2, 36, 36, 16, device=device)
    merged = model.merge(x.permute(0, 3, 1, 2)).permute(0, 2, 3, 1)
    shifted = torch.roll(merged, (-3, -3), (1, 2))
    pieces = windows(shifted)
    restored = pieces.reshape(2, 3, 3, 6, 6, 32).transpose(2, 3).reshape_as(merged)
    torch.testing.assert_close(torch.roll(restored, (3, 3), (1, 2)), merged)
    mask = attention_mask(3)
    base.require(mask[2, 2, 3] and not mask[2, 1, 2] and not mask.all(-1).any(), "移位屏蔽异常")
    gates, load, aux = model.moe.route(merged[:, :17])
    torch.testing.assert_close(gates.sum(-1), torch.ones_like(gates[..., 0]))
    base.require((gates.gt(0).sum(-1) == 2).all().item(), "专家数量异常")
    aux.backward()
    grad = float(model.moe.router.weight.grad.norm())
    base.require(np.isfinite(grad) and grad > 0, "路由辅助梯度无效")
    return dict(input=list(x.shape), merged=list(merged.shape), shifted=list(shifted.shape),
                windows=list(pieces.shape), shift_reversed=True, wrap_blocked=True,
                top2=True, experts=4, gate_error=float((gates.sum(-1)-1).abs().max().detach()),
                aux_grad_norm=grad, load=load.tolist())


def run(prefix):
    base.require(prefix.isidentifier(), "运行名非法")
    torch.set_num_threads(6)
    torch.backends.cudnn.deterministic = True
    base.require(torch.cuda.is_available(), "本次预案需要 GPU，请检查 CUDA 环境")
    device = torch.device("cuda")
    features, archive, source = base.load_inputs(base.LOCAL/"issue6_v2")
    base.require(source["columns"][:8] == LOG_COLUMNS, "列顺序不匹配")
    split = base.origins_for(False)
    proof = probe(device)
    plan = digest(base.ROOT/"results/experiment_plan.md")
    common = dict(data="issue6_v2", source=source, ranges=split, epochs=4, batch=16, lr=.001,
                  history=4, weight_decay=.01, plan_sha256=plan, python=platform.python_version(),
                  numpy=np.__version__, torch=str(torch.__version__), cuda=torch.version.cuda,
                  device=torch.cuda.get_device_name(), test_evaluated=False, smoke=False)
    print(common["device"], proof, flush=True)
    with archive:
        for variant in VARIANTS:
            data, stats = base.inputs(features, split, device, variant=variant)
            for seed in SEEDS:
                name = f"{prefix}_{variant}_{seed}"
                out = base.LOCAL/name
                params = dict(common, seed=seed, run=name, variant=variant, normalization=stats)
                if (out/"manifest.json").exists():
                    prior = base.read(out/"manifest.json")
                    expected = dict(params, ranges={k: list(v) for k, v in split.items()})
                    base.require(prior["config"] == expected, "已存在不同配置，请用新运行名")
                    for record in prior["products"].values():
                        base.require(digest(out/record["weights"]) == record["sha256"], "已完成的权重已改变")
                    continue
                out.mkdir(exist_ok=False)
                base.save(out/"config.json", params)
                print(name, flush=True)
                reports = {}
                for product in base.WINDOWS:
                    reports[product] = base.run_product(product, data, archive, out, params, device)
                base.save(out/"manifest.json", dict(config=params, products=reports, proof=proof))
            del data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="issue9")
    args = parser.parse_args()
    try:
        run(args.prefix)
    except (OSError, ValueError, KeyError, RuntimeError, AssertionError) as error:
        sys.exit(f"实验中止，请核对输入和运行目录。{error}")
