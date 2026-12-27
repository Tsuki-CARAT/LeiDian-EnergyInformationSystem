"""Read back each published frame, optionally checking the #30 and #16 consumers."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from forecast_check import BINS, grades, score, stamp, window
from line_risk import inventory, rank

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "02_原始数据"
OUT = ROOT / "results/forecast_exports"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path, expected=None):
    raw = path.read_bytes()
    if expected:
        require(hashlib.sha256(raw).hexdigest() == expected, "文件与索引摘要不一致")
    return json.loads(raw)


def verify_pair(entry, lines, lock, ref):
    stem, meta = entry["stem"], entry["identity"]
    product, head = meta["product"], meta["head"]
    spec = lock["products"][product]
    policy = spec["heads"][head - 1]["methods"][spec["method"]]
    require(meta["model_version"] == spec["version"] and meta["stage"] == "frozen"
            and meta["threshold"] == float(np.float32(policy["threshold"]))
            and meta["calibration_version"] == spec["method"] + "-" + policy["parameter_sha256"]
            and meta["threshold_source"] == "maxCSI-" + spec["scan_sha256"]
            and meta["calibration_source"] == "val-" + lock["freeze_id"]
            and meta["data_version"] == "csv-v2-202606", "预测版本或阈值来源错位")
    frame = read(OUT / f"{stem}.frame.json", meta["frame_sha256"])
    side = read(OUT / f"{stem}.sidecar.json", entry["sidecar_sha256"])
    audit = (OUT / f"{stem}.verification.json").read_bytes()
    require(stem.endswith("-" + entry["sidecar_sha256"][:16] + "-" +
                          hashlib.sha256(audit).hexdigest()[:12]), "对照文件与索引摘要不符")
    check = json.loads(audit)
    require(meta == side["identity"] == check["identity"] and not frame["is_mock"]
            and frame["frame_time"] == meta["frame_time"] and frame["product"] == product
            and frame["model_version"] == meta["model_version"]
            and check["sidecar_sha256"] == entry["sidecar_sha256"], "帧未对齐")
    grid = np.asarray(frame["probability_grid"])
    require(rank(grid, lines) == side["risks"], "线路复算不符")
    require(check["grade_lower_bounds"] == BINS, "分级规则错误")
    for field in BINS:
        values = grid if field == "probability" else np.asarray(side[field])
        require(values.shape == (65, 71) and
                grades(values, field).tolist() == check["grades"][field], "预测分级不符")
    count = np.zeros((65, 71), dtype=int)
    peak = np.zeros((65, 71), dtype=np.float32)
    for event in check["lightning_points"]:
        r, c = event["row"], event["col"]
        require(0 <= r < 65 and 0 <= c < 71 and event["cell_id"] == r * 71 + c
                and meta["valid_start"] <= event["event_time"] < meta["valid_end"], "实况时空错位")
        count[r, c] += 1
        peak[r, c] = max(peak[r, c], abs(event["current_ka"]))
    require(count.tolist() == check["actual_count"] and peak.tolist() == check["actual_peak_ka"]
            and score(grid, count > 0, meta["threshold"]) == check["metrics"], "逐点实况或分数不符")
    require(ref["threshold"] == policy["threshold"], "验证段阈值不一致")
    return frame, side, check


def consumers(entry, frame, side, check, process, lines, client):
    from scripts.verify_issue20 import query

    meta = entry["identity"]
    forecast = dict(product=meta["product"], head=meta["head"])
    dt = meta["frame_time"]
    response = client.get("/api/forecast", params=dict(time=dt, **forecast))
    require(response.status_code == 200 and response.headers.get("cache-control") == "no-store",
            "大屏预测接口不可用或缓存配置错误")
    payload = response.json()
    require(frame == payload["frame"] and payload["rank"] == side["risks"] and
            payload["meta"]["sidecar_sha256"] == entry["sidecar_sha256"]
            and all(payload[k] == side[k] for k in ("conditional_count", "conditional_peak_ka")),
            "大屏接口未返回同版数据")
    cell = int(np.argmax(frame["probability_grid"]))
    row, col = divmod(cell, 71)
    result = query("query_grid_probability", time=dt, forecast=forecast, cell_id=cell)
    require(result["sidecar_sha256"] == entry["sidecar_sha256"] and
            result["prob_mean"] == frame["probability_grid"][row][col] and
            result["count"]["mean"] == side["conditional_count"][row][col] and
            result["intensity"]["mean"] == side["conditional_peak_ka"][row][col],
            "智能体单格概率、次数或强度不符")
    ranked = query("rank_risk_lines", time=dt, forecast=forecast, top_n=20)
    require(ranked["sidecar_sha256"] == entry["sidecar_sha256"] and
            len(ranked["rank"]) == len(payload["rank"]) and
            all(all(r[k] == v for k, v in original.items())
                for r, original in zip(ranked["rank"], payload["rank"])), "智能体线路排行不符")
    data = dict(frame=payload["frame"], meta=payload["meta"], rank=payload["rank"],
                lines={line.name: [line.cells, line.voltage, line.faults] for line in lines},
                metrics=check["metrics"], actual=check["actual_count"])
    process.stdin.write(json.dumps(data, allow_nan=False) + "\n")
    process.stdin.flush()
    require(process.stdout.readline().strip() == "ok", "大屏适配或显示隔离检查失败")


def verify(process=None, client=None):
    raw = (OUT / "index.json").read_bytes()
    key = hashlib.sha256(raw).hexdigest()
    report = read(OUT / f"validation-{key}.json")
    lock = read(ROOT / "model_training/experiments/issue10/frozen/manifest.json")
    scores = read(ROOT / "model_training/results/metrics.json")
    require(key == report["index_sha256"] and
            scores["freeze_id"] == report["freeze_id"] == lock["freeze_id"], "验证摘要错位")
    start, end = report["exported"]
    require(2006 <= start < end <= 2340 and 2 <= end - start <= 96, "起报范围错误")
    expected = {}
    for product, spec in lock["products"].items():
        for h in spec["heads"]:
            i = h["head"]
            ref = scores["splits"]["validation"][product]["heads"][i-1]["methods"][spec["method"]]["point"]
            item = report["products"][product]["heads"][i-1]
            require(item["head"] == i and item["threshold"] == ref["threshold"] and
                    all(item["metrics"][k] == ref[k] for k in ("tp","fp","fn","tn","POD","FAR","CSI")),
                    "全验证段复算与 #10 不一致")
            lo, hi = window(product, i)
            for t in range(start, end):
                expected[product, i, stamp(t)] = (stamp(t + lo), stamp(t + hi), ref)
    lines = inventory(SOURCE)
    catalog = json.loads(raw)
    require(catalog["schema_version"] == "m6-index-1", "索引版本不符")
    for entry in catalog["entries"]:
        meta = entry["identity"]
        a, b, ref = expected.pop((meta["product"], meta["head"], meta["frame_time"]))
        require((a, b) == (meta["valid_start"], meta["valid_end"]), "有效期不一致")
        frame, side, check = verify_pair(entry, lines, lock, ref)
        if process is not None:
            consumers(entry, frame, side, check, process, lines, client)
    require(not expected, "缺少预测帧")
    if client is not None:
        for t in (start - 1, end):
            response = client.get("/api/forecast", params=dict(time=stamp(t), product="1h_3h", head=2))
            require(response.status_code >= 400 and "不可用" in response.text
                    and "probability_grid" not in response.text, "缺帧时未拒绝请求")
    print("已核对", len(catalog["entries"]), "份预测与实况。", "已验证两个消费端。" if process else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clients", type=Path, help="包含 pr30 和 pr16 快照的目录")
    opts = parser.parse_args()
    if not opts.clients:
        return verify()
    os.environ.update(LIGHTNING_DATA_SOURCE="local", LIGHTNING_AGENT_PLANNER="rule",
                      LIGHTNING_DATA_DIR=str(SOURCE), LIGHTNING_FORECAST_DIR=str(OUT))
    sys.path.insert(0, str((opts.clients / "pr30").resolve()))
    from fastapi.testclient import TestClient

    from realtime.replay_gateway import app

    cmd = ["node", str(Path(__file__).with_name("verify_dashboard.mjs")), str(opts.clients / "pr16")]
    with tempfile.TemporaryDirectory() as tmp, TestClient(app) as client:
        with subprocess.Popen(cmd + [tmp], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, encoding="utf8") as process:
            verify(process, client)
            process.stdin.close()
            require(process.wait(timeout=20) == 0, "大屏进程退出异常")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, RuntimeError, TypeError) as exc:
        raise SystemExit(f"核验失败，预测不可用，请清空旧结果。{exc}") from exc
