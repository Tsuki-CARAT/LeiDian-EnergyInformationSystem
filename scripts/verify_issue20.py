"""Local export acceptance. Never write frames, business values or traces to the repository."""

import argparse
import json
import math

from agent.data_provider import STEP, DataError, ToolInputError, parse_time
from agent.forecast import HEAD_COUNTS
from agent.local_forecasts import Index, Sidecar, dashboard
from scripts.agent_tools import execute_tool


def require(condition, message):
    if not condition:
        raise DataError(message)


def query(name, **kwargs):
    r = execute_tool(name, kwargs)
    require(r["ok"], r.get("error", "工具不可用。"))
    return r["data"]


def verify(frozen=False):
    caps = query("get_data_capabilities")
    require(not caps["is_mock"], "请设置 LIGHTNING_DATA_SOURCE=local。")
    require(not caps["forecast_errors"], "存在无法核验的帧，请检查预测索引与风险表。")
    for product in HEAD_COUNTS:
        samples = [
            r
            for r in caps["forecast_ranges"]
            if r["product"] == product
            and r["frames"] >= 2
            and (
                not frozen
                or (r["stage"] == "frozen" and r["count_available"] and r["intensity_available"])
            )
        ]
        require(samples, f"{product} 缺少满足要求的同版连续两帧。")
        sample = samples[0]
        forecast = dict(product=product, head=sample["head"])
        for i in range(2):
            time = (parse_time(sample["start"]) + i * STEP).isoformat()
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
            for cell in {0, 4614, raw.index(max(raw))}:
                one = query("query_grid_probability", cell_id=cell, **args)
                require(
                    one["prob_mean"] == raw[cell]
                    and one["sidecar_sha256"] == meta["sidecar_sha256"],
                    "单格概率或帧版本不一致。",
                )
            require(
                len(rank["rank"]) == len(payload["rank"]) == len(caps["line_ids"]), "排行缺少线路。"
            )
            for row, ranked in zip(payload["rank"], rank["rank"], strict=True):
                line = query("assess_line_risk", line_id=row["line_id"], **args)
                require(
                    line["sidecar_sha256"] == meta["sidecar_sha256"]
                    and all(line[k] == ranked[k] == v for k, v in row.items()),
                    "单线与排行不一致。",
                )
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
