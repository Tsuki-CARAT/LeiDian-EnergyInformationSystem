"""Export #10 frozen validation predictions and verify all heads against the original ledger."""
import argparse
import hashlib
import json
import os
import tempfile

import numpy as np
import torch
from forecast_check import (
    BINS,
    conditional_errors,
    grades,
    observations,
    score,
    stamp,
    targets,
    window,
)
from issue10_calibration import apply
from issue10_final import SCORES, STUDY, checked_split
from issue10_freeze import INPUT, LINES, base, fingerprint, load_lock, verify_source
from lei_dian_contract import make_frame
from line_risk import SCENARIOS, inventory, rank, sensitivity
from train_precision import BATCH, Forecast
from verify_storm import direct

ROOT = base.ROOT.parent
SOURCE = ROOT / "02_原始数据"
OUT = ROOT / "results/forecast_exports"
require = base.require


def encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf8")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def publish(path, raw):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(raw)
    os.replace(tmp.name, path)


# Keep #10's grad context. inference_mode can select a different attention kernel.
@torch.no_grad()
def infer(features, lock, product, start, stop):
    """Match the batch shape, preprocessing and CPU sigmoid of #10. Retain both auxiliary maps."""
    spec = lock["products"][product]
    comp = spec["component"]
    net = Forecast(len(spec["heads"]), spec["variant"])
    net.load_state_dict(torch.load(base.ROOT / comp["weights"], map_location="cpu", weights_only=True))
    net.cuda().eval()
    bias = torch.from_numpy(np.load(base.ROOT / comp["bias"])).cuda() if comp["bias"] else 0
    stats = lock["normalization"]
    x = torch.from_numpy(base.transform(features[start - 3:stop], "log")).cuda()
    x.sub_(x.new_tensor(stats["mean"])).div_(x.new_tensor(stats["std"]))
    x = x.permute(0, 3, 1, 2).contiguous()
    x[:, spec["mask_indices"]] = 0.
    batches = []
    for i in range(0, stop - start, BATCH):
        j = min(i + BATCH, stop - start)
        z, count, peak, _, _ = net(base.history((x, 3), i, j).contiguous())
        batches.append(((z + bias if comp["bias"] else z).cpu(), count.cpu(), peak.cpu()))
    logits, counts, peaks = (torch.cat(v) for v in zip(*batches))
    result = [v.movedim(1, 0).flatten(2).numpy() for v in
              (logits.sigmoid(), counts.expm1_(), peaks.expm1_())]
    require(all(np.all(np.isfinite(v) & (v >= 0)) for v in result), "模型输出无效")
    return result


def save_frame(product, spec, h, origin, fields, lines, actual, points, cut, directory):
    num = h["head"]
    method = spec["method"]
    a, b = window(product, num)
    p, count, peak = (v.reshape(65, 71) for v in fields)
    frame = make_frame(stamp(origin), product, p, mock=False, model_version=spec["version"])
    raw = encode(frame)
    meta = dict(frame_time=frame["frame_time"], product=product, head=num,
                valid_start=stamp(origin + a), valid_end=stamp(origin + b),
                model_version=spec["version"], calibration_version=method + "-" +
                h["methods"][method]["parameter_sha256"], calibration_source="val-" + STUDY,
                threshold=float(np.float32(cut)), threshold_source="maxCSI-" + spec["scan_sha256"],
                stage="frozen", data_version="csv-v2-202606", frame_sha256=sha(raw))
    rows = rank(p, lines)
    side = encode(dict(identity=meta, risks=rows, conditional_count=count.tolist(),
                       conditional_peak_ka=peak.tolist()))
    # Keep actual events out of the frame and sidecar consumed by inference clients.
    obs_count, obs_peak = actual
    truth = obs_count > 0
    point = score(p.ravel(), truth, cut)
    reference = direct(p.ravel(), truth, cut)
    require(all(reference[k] == v for k, v in point.items()), "逐帧复算与 #10 不符")
    classes = {k: grades(v.reshape(65, 71), k).tolist()
               for k, v in zip(BINS, fields, strict=True)}
    audit = encode(dict(identity=meta, sidecar_sha256=sha(side), grade_lower_bounds=BINS,
                        grades=classes, metrics=point, actual_count=obs_count.reshape(65, 71).tolist(),
                        actual_peak_ka=obs_peak.reshape(65, 71).tolist(),
                        lightning_points=[e for group in points for e in group]))
    stem = f"{product}-{origin}-h{num:02d}-{sha(side)[:16]}-{sha(audit)[:12]}"
    for suffix, content in (("frame", raw), ("sidecar", side), ("verification", audit)):
        (directory / f"{stem}.{suffix}.json").write_bytes(content)
    return dict(stem=stem, identity=meta, sidecar_sha256=sha(side))


def verify_head(spec, params, i, raw, actual, packed, ref):
    h = spec["heads"][i]
    method = spec["method"]
    parameter = params["heads"][i]
    value = parameter["methods"][method]
    cut = value["threshold"]
    expected = h["methods"][method]
    require(parameter["head"] == h["head"] == ref["head"] == i + 1 and
            h["window"] == parameter["window"] == ref["window"] and
            cut == expected["threshold"] and fingerprint(value["params"]) == expected["parameter_sha256"],
            "预测头、校准器或阈值不匹配")
    calibrated = apply(raw, method, value["params"])
    truth = actual > 0
    require(np.array_equal(truth, base.unpack_head(packed)), "实况与 #10 打包标签不一致")
    totals = score(calibrated, truth, cut)
    old = ref["methods"][method]["point"]
    require(old["threshold"] == cut and all(old[k] == v for k, v in totals.items()),
            f"验证段第 {i+1} 头未能复现 #10")
    return calibrated, cut, totals


def export_product(product, features, archive, lock, params, ref, data, lines, span, chosen, directory):
    start, stop = span
    counts, peaks, events = data
    spec = lock["products"][product]
    require(ref["version"] == spec["version"] and ref["method"] == spec["method"], "模型版本不符")
    probs, c_pred, k_pred = infer(features, lock, product, start, stop)
    labels = archive[base.PRODUCT_ARRAYS[product][0]]
    scenarios = np.zeros((len(SCENARIOS), 3), dtype=np.int64)
    maxima = np.zeros(len(SCENARIOS))
    highest = 0.
    entries, checks = [], []
    for i, h in enumerate(spec["heads"]):
        offsets = window(product, i + 1)
        require(list(offsets) == h["window"], "预测窗口错位")
        n, k = targets(counts, peaks, stop - start, offsets)
        p, cut, metrics = verify_head(spec, params, i, probs[i], n,
                                      labels[i, start:stop], ref["heads"][i])
        checks.append(dict(head=i + 1, threshold=cut, metrics=metrics,
                           count=conditional_errors(c_pred[i], n, n > 0, "conditional_count"),
                           peak=conditional_errors(k_pred[i], k, n > 0, "conditional_peak_ka")))
        totals, high, tower = sensitivity(p, lines)
        scenarios += totals
        maxima = np.maximum(maxima, high)
        highest = max(highest, tower)
        for t in chosen:
            j = t - start
            batch = (p[j], c_pred[i, j], k_pred[i, j])
            points = events[j + offsets[0]:j + offsets[1]]
            entries.append(save_frame(product, spec, h, t, batch, lines, (n[j], k[j]),
                                      points, cut, directory))
    print(product, len(checks), "heads verified,", len(entries), "frames", flush=True)
    return entries, dict(heads=checks, sensitivity=dict(zip(SCENARIOS, scenarios.tolist())),
                         max_score=dict(zip(SCENARIOS, maxima.tolist())), max_tower=highest)


def run(first, size):
    lock, index = load_lock()
    summary = base.read(SCORES)
    require(lock["freeze_id"] == STUDY == summary["freeze_id"], "模型与终评版本不一致")
    with np.load(INPUT / "origins.npz") as masks:
        start, stop = checked_split("validation", masks["validation"])
    require(2 <= size <= 96 and start <= first and first + size <= stop,
            "起报未覆盖，请选择验证段内连续 2 至 96 个时刻")
    verify_source()
    lines = inventory(SOURCE)
    torch.set_num_threads(24)
    torch.backends.cudnn.deterministic = True
    features, archive, source = base.load_inputs(INPUT)
    require(source == lock["source"] == summary["source"], "输入数据版本不符")
    OUT.mkdir(parents=True, exist_ok=True)
    entries = []
    report = dict(freeze_id=STUDY, validation=[start, stop], exported=[first, first + size],
                  lines=len(lines), towers=sum(len(line.cells) for line in lines), products={})
    with archive, tempfile.TemporaryDirectory(dir=OUT) as tmp:
        directory = OUT / tmp
        end = stop + 95
        require(archive["frame_times"][start:end].tolist() == [stamp(i) for i in range(start, end)],
                "起报时间与数据不一致")
        data = observations(SOURCE / "lightning_points_202606.csv", start, end)
        for key, raw in zip(("lightning_count", "max_abs_current_ka"), data[:2]):
            require(np.array_equal(archive[key][start:end].reshape(end - start, -1), raw),
                    "逐点复算与原格点场不一致 " + key)
        for product in LINES:
            result, report["products"][product] = export_product(
                product, features, archive, lock, index["products"][product],
                summary["splits"]["validation"][product], data, lines, (start, stop),
                range(first, first + size), directory)
            entries.extend(result)
        require(len(entries) == 34 * size == len({e["stem"] for e in entries}), "导出数量或命名冲突")
        for path in list(directory.iterdir()):
            os.replace(path, OUT / path.name)
    catalog = encode(dict(schema_version="m6-index-1", entries=entries))
    report["index_sha256"] = sha(catalog)
    publish(OUT / ("validation-" + sha(catalog) + ".json"), encode(report))
    publish(OUT / "index.json", catalog)
    print("已发布", len(entries), "份预测，索引摘要", sha(catalog))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--first", type=int, default=2006, help="验证起报帧号，零基")
    cli.add_argument("--size", type=int, default=2, help="连续起报个数，2 至 96")
    args = cli.parse_args()
    try:
        run(args.first, args.size)
    except (OSError, RuntimeError, KeyError, ValueError, TypeError) as exc:
        cli.error(f"本次预测不可用，禁止沿用旧帧。{exc}")
