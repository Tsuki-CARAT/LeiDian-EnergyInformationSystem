"""Reproduce frozen June hindcasts, independent of the validation-only JSON exports.

Run from project root with the #10 Python 3.12 CUDA environment. No training or
label files are written. Layout per product is [origin - 24, head - 1, channel,
row, col] in little-endian float32. Channels are calibrated probability,
conditional count and conditional peak kA. Actual events stay in the CSV.
"""

import hashlib
import importlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRAIN = ROOT / "model_training"
sys.path[:0] = [str(TRAIN / "scripts"), str(TRAIN)]
OUT = ROOT / "results/forecast_history/june-2026"
FIRST, STOP = 24, 2880


def run():
    import duckdb
    import numpy as np
    import torch
    import training_features as tf
    from source_checks import weather_cube

    export = importlib.import_module("04_line_risk")
    lock, params = export.load_lock()
    export.verify_source()
    require = export.require
    torch.set_num_threads(24)
    torch.backends.cudnn.deterministic = True
    require(torch.cuda.is_available(), "需要原训练 CUDA 环境")
    features, archive, source = export.base.load_inputs(export.INPUT)
    require(source == lock["source"] and lock["freeze_id"] == export.STUDY, "冻结输入不一致")
    with archive:
        counts = archive["lightning_count"]
        peaks = archive["max_abs_current_ka"]
    with duckdb.connect() as db:
        weather = weather_cube(db, ROOT / "02_原始数据/weather_1h_2km.csv")
    coords, fill = tf.position(), tf.weather_fit(weather)
    # Only inference can extend beyond the final labelled origin. The model
    # takes historical inputs and requires no future labels to make a forecast.
    old_limit = tf.LABEL_START_COUNT
    require(len(features) == old_limit and len(counts) == STOP, "输入时长不一致")
    try:
        tf.LABEL_START_COUNT = STOP
        tail = np.stack(
            [tf.frame(t, counts, peaks, weather, fill, coords) for t in range(old_limit - 96, STOP)]
        )
    finally:
        tf.LABEL_START_COUNT = old_limit
    require(np.array_equal(features[-96:], tail[:96]), "跨日特征与训练版本不一致")
    require(np.isfinite(tail).all(), "末日特征缺失")
    x = np.concatenate([features, tail[96:]])
    # The training history() function repeats the earliest valid snapshot for
    # the first three histories. Never feed the alignment zeros from issue6.
    x[FIRST - 3 : FIRST] = x[FIRST]
    del features, weather, counts, peaks
    OUT.mkdir(parents=True, exist_ok=True)
    require(not (OUT / "month.json").exists(), "已发布的全月结果不会被覆盖")
    info = dict(
        format="june-hindcast-v1", freeze_id=lock["freeze_id"], start=FIRST, stop=STOP, products={}
    )
    a, b = lock["split"]["leakage_safe_start_ranges_half_open"]["validation"]
    # Preserve the validation batch boundaries for exact comparison to #11.
    spans = [
        (lo, min(lo + 336, end))
        for first, end in [(FIRST, a), (a, b), (b, STOP)]
        for lo in range(first, end, 336)
    ]
    for product, spec in lock["products"].items():
        n = len(spec["heads"])
        path = OUT / (product + ".f32")
        tmp = path.with_suffix(".f32.part")
        hashes = bytearray()
        with tmp.open("wb") as f:
            for lo, hi in spans:
                prob, count, peak = export.infer(x, lock, product, lo, hi)
                for i, head in enumerate(params["products"][product]["heads"]):
                    method = spec["method"]
                    policy = head["methods"][method]
                    frozen = spec["heads"][i]["methods"][method]
                    require(
                        head["head"] == i + 1
                        and export.fingerprint(policy["params"]) == frozen["parameter_sha256"]
                        and policy["threshold"] == frozen["threshold"],
                        "校准参数不一致",
                    )
                    prob[i] = export.apply(prob[i], method, policy["params"])
                require(np.all((prob >= 0) & (prob <= 1)), "概率越界")
                for i in range(hi - lo):
                    block = np.stack([prob[:, i], count[:, i], peak[:, i]], axis=1)
                    block = block.astype("<f4", copy=False)
                    for row in block:
                        hashes.extend(hashlib.sha256(row.tobytes()).digest())
                    f.write(block.tobytes())
                del prob, count, peak
                print(product, lo, hi, flush=True)
        require(tmp.stat().st_size == (STOP - FIRST) * n * 3 * 4615 * 4, "输出长度不符")
        os.replace(tmp, path)
        path.with_suffix(".sha256").write_bytes(hashes)
        info["products"][product] = dict(
            heads=n, version=spec["version"], index_sha256=hashlib.sha256(hashes).hexdigest()
        )
    # Re-read all stored grids and compare the existing JSON exports before publication.
    checked = 0
    for product, spec in lock["products"].items():
        size = len(spec["heads"])
        data = np.memmap(
            OUT / (product + ".f32"), dtype="<f4", mode="r", shape=(STOP - FIRST, size, 3, 65, 71)
        )
        hashes = (OUT / (product + ".sha256")).read_bytes()
        for j, fields in enumerate(data.reshape(-1, 3, 65, 71)):
            require(
                hashlib.sha256(fields.tobytes()).digest() == hashes[j * 32 : j * 32 + 32],
                "磁盘校验失败",
            )
        for directory in (OUT.parent / "2026-06-23", ROOT / "results/forecast_exports"):
            for entry in export.base.read(directory / "index.json")["entries"]:
                meta = entry["identity"]
                if meta["product"] != product:
                    continue
                origin = int(entry["stem"].split("-")[1])
                require(export.stamp(origin) == meta["frame_time"], "时间错位")
                stem = entry["stem"]
                frame = export.base.read(directory / (stem + ".frame.json"))
                side = export.base.read(directory / (stem + ".sidecar.json"))
                expected = [
                    frame["probability_grid"],
                    side["conditional_count"],
                    side["conditional_peak_ka"],
                ]
                require(
                    np.array_equal(data[origin - FIRST, meta["head"] - 1], expected),
                    "与已发布的预测不一致 " + stem,
                )
                checked += 1
        del data
    tmp = OUT / "month.json.part"
    tmp.write_text(json.dumps(info, indent=2), encoding="utf8")
    os.replace(tmp, OUT / "month.json")
    print("Published", (STOP - FIRST) * 34, "identical to prior exports", checked)


if __name__ == "__main__":
    run()
