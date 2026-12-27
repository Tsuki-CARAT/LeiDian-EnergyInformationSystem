"""Local export acceptance. Never write frames, business values or traces to the repository."""

import argparse
import hashlib
import json
import math

from agent.data_provider import DAY, ROOT, STEP, DataError, ToolInputError, parse_time, read_json
from agent.forecast import HEAD_COUNTS
from agent.forecast_verification import verify_window
from agent.local_forecasts import INDEX, Index, Sidecar, catalog, dashboard, manifest, root
from scripts.agent_tools import execute_tool


def require(condition, message):
    if not condition:
        raise DataError(message)


def query(name, **kwargs):
    r = execute_tool(name, kwargs)
    require(r["ok"], r.get("error", "工具不可用。"))
    return r["data"]


def verify_field(caps, time, forecast, *, expected=None):
    payload = dashboard(time, forecast)
    meta = payload["meta"]
    raw = [p for row in payload["frame"]["probability_grid"] for p in row]
    args = dict(time=time, forecast=forecast)
    grid = query("query_grid_probability", **args)
    rank = query("rank_risk_lines", top_n=20, **args)
    require(
        grid["sidecar_sha256"] == meta["sidecar_sha256"] == rank["sidecar_sha256"]
        and grid["prob_max"] == max(raw)
        and math.isclose(grid["prob_mean"], sum(raw) / len(raw))
        and grid["cells_ge_threshold"] == sum(p >= meta["threshold"] for p in raw),
        "模型、格点工具与大屏接口统计不一致。",
    )
    if expected is not None:
        require(
            meta["sidecar_sha256"] == expected and meta["stage"] == "frozen",
            "核验期间导出版本发生变化，请重试。",
        )
        verify_window(time, forecast, expected)
    for cell in {0, 4614, raw.index(max(raw))}:
        one = query("query_grid_probability", cell_id=cell, **args)
        for key, field in (("count", "conditional_count"), ("intensity", "conditional_peak_ka")):
            if payload[field] is not None:
                require(
                    one[key]["mean"] == payload[field][cell // 71][cell % 71], "次数或强度不一致。"
                )
        require(
            one["prob_mean"] == raw[cell] and one["sidecar_sha256"] == meta["sidecar_sha256"],
            "单格概率或帧版本不一致。",
        )
    require(len(rank["rank"]) == len(payload["rank"]) == len(caps["line_ids"]), "排行缺少线路。")
    for row, ranked in zip(payload["rank"], rank["rank"], strict=True):
        line = query("assess_line_risk", line_id=row["line_id"], **args)
        require(
            line["sidecar_sha256"] == meta["sidecar_sha256"]
            and all(line[k] == ranked[k] == v for k, v in row.items()),
            "单线与排行不一致。",
        )


def check_summary(directory, digest):
    """Bind the #11 release to the #10 validation ledger, without scoring the test set."""
    lock = manifest()
    report = read_json(directory / f"validation-{digest}.json")
    scores = read_json(ROOT / "model_training/results/metrics.json")
    try:
        start, end = report["exported"]
        lo, hi = lock["split"]["leakage_safe_start_ranges_half_open"]["validation"]
        require(
            report["index_sha256"] == digest
            and report["freeze_id"] == scores["freeze_id"] == lock["freeze_id"]
            and report["validation"] == [lo, hi]
            and type(start) is int
            and type(end) is int
            and lo <= start < end <= hi
            and 2 <= end - start <= 96,
            "导出摘要、冻结版本或验证区间不符。",
        )
        for product, total in HEAD_COUNTS.items():
            method = lock["products"][product]["method"]
            items = report["products"][product]["heads"]
            refs = scores["splits"]["validation"][product]["heads"]
            require(len(items) == len(refs) == total, "验证摘要缺少预测头。")
            for head, (item, ref) in enumerate(zip(items, refs, strict=True), 1):
                point = ref["methods"][method]["point"]
                require(
                    item["head"] == ref["head"] == head
                    and item["threshold"] == point["threshold"]
                    and all(
                        item["metrics"][k] == point[k]
                        for k in ("tp", "fp", "fn", "tn", "POD", "FAR", "CSI")
                    ),
                    "验证段逐头指标与 #10 不一致。",
                )
    except (TypeError, KeyError, ValueError, IndexError):
        raise DataError("冻结验证摘要字段不完整。") from None
    return start, end


def verify_all(caps):
    directory = root()
    require(directory is not None, "请设置 LIGHTNING_FORECAST_DIR。")
    try:
        digest = hashlib.sha256((directory / INDEX).read_bytes()).hexdigest()
        entries = catalog(directory)
        start, end = check_summary(directory, digest)
        expected = {
            (DAY + i * STEP, product, head)
            for i in range(start, end)
            for product, n in HEAD_COUNTS.items()
            for head in range(1, n + 1)
        }
        require(entries.keys() == expected, "导出缺帧、缺头或包含未登记时段，无法完成全量核验。")
        for (dt, product, head), item in entries.items():
            verify_field(
                caps, dt.isoformat(), dict(product=product, head=head), expected=item.sidecar_sha256
            )
        require(
            hashlib.sha256((directory / INDEX).read_bytes()).hexdigest() == digest,
            "核验期间预测索引已更新，请重试。",
        )
    except OSError:
        raise DataError("预测索引不可用，请重新检查导出。") from None
    return f"冻结核验通过，三条产品线 34 个头、{end - start} 个连续起报，共 {len(expected)} 份，已核对同窗实况。"


def verify(frozen=False):
    caps = query("get_data_capabilities")
    require(not caps["is_mock"], "请设置 LIGHTNING_DATA_SOURCE=local。")
    require(not caps["forecast_errors"], "存在无法核验的帧，请检查预测索引与风险表。")
    if frozen:
        require(
            all(
                any(
                    r["product"] == p
                    and r["stage"] == "frozen"
                    and r["frames"] >= 2
                    and r["count_available"]
                    and r["intensity_available"]
                    for r in caps["forecast_ranges"]
                )
                for p in HEAD_COUNTS
            ),
            "每条产品线须有同版连续两帧，且包含冻结次数及强度。",
        )
        return verify_all(caps)
    for product in HEAD_COUNTS:
        samples = [
            r for r in caps["forecast_ranges"] if r["product"] == product and r["frames"] >= 2
        ]
        require(samples, f"{product} 缺少满足要求的同版连续两帧。")
        sample = samples[0]
        forecast = dict(product=product, head=sample["head"])
        for i in range(2):
            time = (parse_time(sample["start"]) + i * STEP).isoformat()
            verify_field(caps, time, forecast)
    return "三条产品线各两帧已核对，覆盖格点、全线路与大屏取数接口。"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    opts = parser.add_mutually_exclusive_group()
    opts.add_argument("--schema", choices=["index", "sidecar"])
    opts.add_argument("--require-frozen", action="store_true")
    args = parser.parse_args()
    if args.schema:
        model = Index if args.schema == "index" else Sidecar
        print(json.dumps(model.model_json_schema(), indent=2, ensure_ascii=False))
        return
    try:
        print(verify(args.require_frozen))
    except (DataError, ToolInputError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
