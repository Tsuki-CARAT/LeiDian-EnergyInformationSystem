"""Reproduce a validation frame from a local #8 run without fitting any model."""
import argparse
import importlib
import sys

import numpy as np
import torch

train = importlib.import_module("02_train_model")


def replay(out, product, head, origin=None):
    manifest = train.read(out/"manifest.json")
    cfg = manifest["config"]
    record = manifest["products"][product]
    lo, hi = cfg["ranges"]["validation"]
    if origin is None:
        origin = lo
    train.require(2006 <= lo <= origin < hi <= 2340, "只允许有效验证起报帧")
    train.require(1 <= head <= len(train.WINDOWS[product]), "预测头编号越界")
    path = out / record["weights"]
    train.require(train.digest(path) == record["sha256"], "权重校验失败")
    x, archive, source = train.load_inputs(train.LOCAL/cfg["data"])
    train.require(source == cfg["source"], "训练输入版本不符")
    with archive:
        stamp = str(archive["frame_times"][origin])
    model = train.RiskNet(len(train.WINDOWS[product]))
    model.load_state_dict(torch.load(path, map_location="cpu", weights_only=True))
    model.eval()
    stats = cfg["normalization"]
    history = torch.tensor(x[origin-3:origin+1])
    history = (history - torch.tensor(stats["mean"])) / torch.tensor(stats["std"])
    with torch.no_grad():
        logits, count, peak, _, _ = model(history.permute(0, 3, 1, 2)[None])
    prob = logits[0, head-1].sigmoid().tolist()
    frame = train.make_frame(stamp, product, prob, model_version=record["version"])
    if origin == lo and head == 1:
        saved = train.read(out/record["preview"]["frame"])
        train.require(frame["frame_time"] == saved["frame_time"] and
                      frame["model_version"] == saved["model_version"], "版本或时间不匹配")
        np.testing.assert_allclose(prob, saved["probability_grid"], rtol=1e-4, atol=1e-5)
        with np.load(out/(product+"_preview.npz")) as preview:
            for name, pred in (("conditional_count", count), ("conditional_peak_ka", peak)):
                np.testing.assert_allclose(pred[0].expm1().numpy(), preview[name], rtol=1e-4, atol=1e-5)
    dest = out/f"replay_{product}_{origin}_head{head}.json"
    train.save(dest, frame)
    print(product, head, stamp, record["version"], dest.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--product", choices=list(train.WINDOWS))
    parser.add_argument("--head", type=int, default=1)
    parser.add_argument("--origin", type=int)
    args = parser.parse_args()
    torch.set_num_threads(6)
    try:
        train.require(args.run.isidentifier(), "请使用本地运行目录名")
        out = train.LOCAL / args.run
        for p in ([args.product] if args.product else train.read(out/"manifest.json")["products"]):
            replay(out, p, args.head, args.origin)
    except (OSError, ValueError, RuntimeError, KeyError, AssertionError) as error:
        sys.exit(f"验证帧复现失败。{error}")
