"""Seven typed, deterministic M6 tools. Only execute_tool is exposed to the graph."""

from datetime import timedelta
from functools import wraps
from inspect import signature
from typing import Annotated, Literal, get_type_hints

from pydantic import ConfigDict, Field, ValidationError, create_model

from agent import local_forecasts, monthly, summaries
from agent.data_provider import (
    HISTORY_MINUTES,
    MAX_CELL_ID,
    SAMPLE,
    TOWERS,
    DataError,
    ToolInputError,
    align,
    data_source,
    index_at,
    observations,
    parse_time,
    provider,
)
from agent.evidence import PREDICTIONS, valid_result
from agent.forecast import HEAD_COUNTS, Selection, validity
from agent.lightning import aggregate
from agent.measures import MEASURES, REPORT_PRIORITIES, library, select_measures

Top = Annotated[int, Field(ge=1, le=20)]
Text = Annotated[str, Field(min_length=1, max_length=100)]
Cell = Annotated[int, Field(ge=0, le=MAX_CELL_ID)]
Level = Literal["红", "橙", "黄", "蓝"]
CORE_TOOLS = {}
TOOL_SCHEMAS = {}
TOOL_INPUTS = {}


def register(outputs):
    """Build schemas from the function signatures and validate before any dispatch."""

    def decorate(func):
        name = func.__name__
        sig = signature(func)
        hints = get_type_hints(func, include_extras=True)
        fields = {
            k: (hints[k], ... if p.default is p.empty else p.default)
            for k, p in sig.parameters.items()
        }
        args_type = create_model(
            name + "Args", __config__=ConfigDict(extra="forbid", strict=True), **fields
        )
        TOOL_INPUTS[name] = args_type
        TOOL_SCHEMAS[name] = {
            "description": func.__doc__,
            "input": args_type.model_json_schema(),
            "output": {
                "type": "object",
                "required": list(outputs),
                "properties": {k: {"type": v} for k, v in outputs.items()},
            },
        }

        @wraps(func)
        def call(*args, **kwargs):
            try:
                query = args_type.model_validate(
                    sig.bind_partial(*args, **kwargs).arguments
                ).model_dump()
            except ValidationError as exc:
                # Reject an explicit bad scope even if the question also lacks a time.
                fields = [error["loc"][0] for error in exc.errors()]
                field = "cell_id" if "cell_id" in fields else fields[0]
                reasons = {
                    "cell_id": f"格点编号 cell_id 必须是 0 到 {MAX_CELL_ID} 之间的整数。",
                    "top_n": "top_n 必须为 1 到 20 的整数。",
                    "top_k": "top_k 必须为 1 到 20 的整数。",
                    "time": "请提供有效起报时间。",
                    "start_time": "请提供起始时间。",
                    "end_time": "请提供有效结束时间。",
                    "lookback_minutes": "请明确起报前实况回看时长（须在可用历史范围内）。",
                    "line_id": "请提供有效线路编号。",
                    "risk_level": "等级仅支持红、橙、黄、蓝。",
                }
                raise ToolInputError(reasons.get(field, "工具参数缺失或不符合接口规范。")) from None
            except TypeError:
                raise ToolInputError("工具参数不符合接口规范。") from None
            local_prediction = name in PREDICTIONS and data_source() == "local"
            if local_prediction:
                local_forecasts.require_available()
            if local_prediction and name != "build_report":
                data, summary, sources = local_forecasts.result(name, query)
            else:
                data, summary, sources = func(**query)
            return dict(
                ok=True,
                tool=name,
                query=query,
                data=data,
                sources=sources,
                caveats=summaries.caveats(name, data),
                summary=summary,
            )

        CORE_TOOLS[name] = call
        return call

    return decorate


def execute_tool(tool: str, args: dict) -> dict:
    if not isinstance(tool, str) or tool not in CORE_TOOLS:
        return {"ok": False, "tool": str(tool), "error": "工具未注册，拒绝执行。"}
    try:
        if not isinstance(args, dict) or not all(isinstance(k, str) for k in args):
            raise ToolInputError("工具入参必须是 JSON 对象。")
        result = CORE_TOOLS[tool](**args)
        if (
            isinstance(result, dict)
            and result.get("ok") is False
            and isinstance(result.get("error"), str)
            and result["error"]
        ):
            return dict(ok=False, tool=tool, error=result["error"])
        if not valid_result(tool, args, result, TOOL_SCHEMAS):
            raise ToolInputError("工具返回缺少必要证据或查询条件不符，已停止。")
        return result
    except (ToolInputError, DataError) as exc:
        return {"ok": False, "tool": tool, "error": str(exc)}
    except TimeoutError:
        return {"ok": False, "tool": tool, "error": "工具响应超时，请稍后重试。"}
    except Exception:
        return {"ok": False, "tool": tool, "error": "工具执行失败，请检查本地数据和配置。"}


FIXTURE = "synthetic:forecast-v1"


def prediction(time, forecast):
    # Local mode reads the verified export. Mock mode keeps the legacy fixture.
    if data_source() == "local":
        if forecast is None:
            raise ToolInputError("请明确预测产品和预测头，例如双头第 2 头。")
        meta, probs, _, _, sources, _ = local_forecasts.lookup(time, forecast)
        return meta, probs, sources[0]
    src = provider()
    dt = parse_time(time)
    frame = index_at(dt)
    meta = dict(
        requested_time=time, frame_time=align(dt).isoformat(), product=src.product, is_mock=True
    )
    if forecast is None:
        return meta, src.probs, SAMPLE
    window = validity(time, **forecast)
    meta.update(forecast, **window, model_version=FIXTURE)
    # Separate deterministic test field. No model output or future observations.
    seed = {"1h_24": 7, "3h_8": 43, "1h_3h": 79}[meta["product"]] + frame * 11 + meta["head"] * 17
    probs = tuple(((i * 31 + seed) % 101) / 100 for i in range(MAX_CELL_ID + 1))
    return meta, probs, FIXTURE


@register(
    {
        "start_time": "string",
        "end_time": "string",
        "total_strokes": "integer",
        "active_cells": "integer",
        "max_current_ka": ["number", "null"],
        "positive": ["integer", "null"],
        "negative": ["integer", "null"],
        "current_unit": "string",
        "is_mock": "boolean",
        "data_version": "string",
        "frames": "array",
        "hotspots": "array",
    }
)
def query_lightning(
    start_time: Text,
    end_time: Text,
    line_id: Text | None = None,
    top_n: Top = 5,
    allow_empty: bool = False,
    detail_order: Literal["time", "peak", "latest"] | None = None,
    detail_size: Top = 10,
    detail_page: Annotated[int, Field(ge=1, le=100000)] = 1,
    detail_sign: Literal["正闪", "负闪"] | None = None,
    only_sign: Literal["正闪", "负闪"] | None = None,
):
    """查询指定起止时间的左闭右开事件窗口，可按线路走廊去重筛选。"""
    data, sources = aggregate(
        start_time,
        end_time,
        line_id,
        top_n,
        allow_empty,
        detail_order=detail_order,
        detail_size=detail_size,
        detail_page=detail_page,
        detail_sign=detail_sign,
        only_sign=only_sign,
    )
    return data, summaries.lightning(data), sources


@register(
    {
        "prob_mean": "number",
        "prob_max": "number",
        "cells_ge_threshold": "integer",
        "cells_ge_expose": "integer",
        "top_cells": "array",
    }
)
def query_grid_probability(
    time: Text,
    line_id: Text | None = None,
    cell_id: Cell | None = None,
    top_n: Top = 5,
    threshold: Annotated[float, Field(ge=0, le=1)] | None = None,
    forecast: Selection | None = None,
):
    """查询未平滑格点概率，线路和单格点二选一。自选统计阈值不改变模型阈值。"""
    meta, probs, source = prediction(time, forecast)
    threshold = 0.2 if threshold is None else threshold
    if line_id and cell_id is not None:
        raise ToolInputError("线路和单格点请任选一种范围。")
    src = provider()
    cells = (
        sorted(set(src.line(line_id)["cells"]))
        if line_id
        else ([cell_id] if cell_id is not None else range(len(probs)))
    )
    values = [(i, probs[i]) for i in cells]
    best = sorted(values, key=lambda x: (-x[1], x[0]))[:top_n]
    data = dict(
        meta,
        line_id=line_id,
        cell_id=cell_id,
        prob_mean=sum(p for _, p in values) / len(values),
        prob_max=best[0][1],
        cells_ge_threshold=sum(p >= threshold for _, p in values),
        threshold=threshold,
        cells_ge_expose=sum(p >= 0.35 for _, p in values),
        top_cells=[dict(cell_id=i, probability=p) for i, p in best],
    )
    return (
        data,
        summaries.grid(data),
        [source] + ([TOWERS] if line_id else []),
    )


risk_level = local_forecasts.risk_level


def line_result(line_id, probs):
    src = provider()
    line = src.line(line_id)
    values = [probs[c] for c in line["cells"]]
    mean = sum(values) / len(values)
    score = mean * (line["voltage_kv"] / 10) * (1 + min(line["historical_fault_count"], 5) * 0.04)
    level = risk_level(score)
    exposed = sum(v >= 0.35 for v in values)
    row = dict(
        line_id=line_id,
        risk_score=score,
        risk_level=level,
        exposed_towers=exposed,
        tower_count=len(values),
        tower_prob_mean=mean,
    )
    row["verdict"] = summaries.verdict(row)
    return row


@register(
    {
        "risk_score": "number",
        "risk_level": "string",
        "exposed_towers": "integer",
        "tower_count": "integer",
        "tower_prob_mean": "number",
        "verdict": "string",
    }
)
def assess_line_risk(line_id: Text, time: Text, forecast: Selection | None = None):
    """查询同版线路风险，按 M4 公式核验全部杆塔。"""
    meta, probs, source = prediction(time, forecast)
    data = {**meta, **line_result(line_id, probs)}
    return (
        data,
        summaries.line(data),
        [source, TOWERS],
    )


@register({"rank": "array", "level_distribution": "object"})
def rank_risk_lines(time: Text, top_n: Top = 5, forecast: Selection | None = None):
    """按未取整风险分排序，等级分布覆盖全部线路。"""
    meta, probs, source = prediction(time, forecast)
    rows = sorted(
        (line_result(line, probs) for line in provider().lines),
        key=lambda v: (-v["risk_score"], v["line_id"]),
    )
    dist = {level: sum(r["risk_level"] == level for r in rows) for level in "红橙黄蓝"}
    data = dict(meta, rank=rows[:top_n], level_distribution=dist)
    return data, summaries.ranking(data), [source, TOWERS]


@register({"items": "array"})
def search_measures(
    query: Text | None = None,
    risk_level: Level | None = None,
    line_id: Text | None = None,
    top_k: Top = 3,
):
    """从本地措施库检索 10 kV 通用建议，保留原文出处，仅关联可核对的规程。"""
    if line_id:
        observations().line(line_id)
    return select_measures(query, risk_level, top_k)


@register(
    {"registered_products": "array", "time": "object", "supported": "array", "unsupported": "array"}
)
def get_data_capabilities():
    """检查实际可用的产品、时段、线路和限制。"""
    src = observations()
    try:
        library()
        available = True
    except DataError:
        available = False
    supported = (
        ["模拟落雷", "格点概率", "模拟线路风险", "模拟预警报告"]
        if src.is_mock
        else ["本地历史落雷"]
    )
    tools = ["get_data_capabilities", "query_lightning"]
    unsupported = [
        "真实预测头或累计预报时段",
        "24 小时逐小时预报",
        "带电作业",
        "跳闸概率",
        "单塔定位",
        "真实在线监测",
    ]
    ranges, errors = ([], []) if src.is_mock else local_forecasts.validated_ranges()
    products = [] if errors else sorted({r["product"] for r in ranges})
    if src.is_mock:
        tools.extend(
            ["query_grid_probability", "assess_line_risk", "rank_risk_lines", "build_report"]
        )
    elif ranges and not errors:
        unsupported.remove("真实预测头或累计预报时段")
        if {r["head"] for r in ranges if r["product"] == "1h_24"} == set(range(1, 25)):
            unsupported.remove("24 小时逐小时预报")
            supported.append("逐小时产品（每次查询一个预测头）")
        supported.extend(["本地格点预测", "线路风险", "线路排行", "本地预警报告"])
        tools.extend(
            [
                "query_grid_probability",
                "assess_line_risk",
                "rank_risk_lines",
                "build_report",
            ]
        )
    else:
        unsupported.extend(["格点预测", "线路风险", "线路排行", "预警报告"])
    if available:
        supported.append("本地措施检索")
        tools.append("search_measures")
    data = dict(
        registered_products=[src.product] if src.is_mock else products,
        forecast_ranges=ranges,
        forecast_errors=errors,
        available_heads={
            product: sorted({r["head"] for r in ranges if r["product"] == product})
            for product in products
        },
        synthetic_heads=HEAD_COUNTS.copy() if src.is_mock else {},
        schema_version=src.version if src.is_mock else ("1.0.0" if products else None),
        data_version=src.version,
        available_tools=tools,
        is_mock=src.is_mock,
        time=dict(start=src.start.isoformat(), end_exclusive=src.end.isoformat(), step_minutes=15),
        line_ids=sorted(src.lines),
        supported=supported,
        unsupported=unsupported,
    )
    summary = summaries.capabilities(data)
    index = monthly.MANIFEST if monthly.enabled(local_forecasts.root()) else local_forecasts.INDEX
    return (
        data,
        summary,
        list(src.sources) + (MEASURES if available else []) + ([index] if ranges else []),
    )


@register({"markdown": "string", "evidence": "array", "top_line": "object"})
def build_report(
    time: Text,
    lookback_minutes: Annotated[int, Field(ge=1, le=HISTORY_MINUTES)],
    top_n: Top = 3,
    forecast: Selection | None = None,
    line_id: Text | None = None,
):
    """使用工具观测生成五段式预警，缺失知识库时保留缺项。"""
    meta, _, _ = prediction(time, forecast)
    dt = align(parse_time(time))
    source = provider() if data_source() == "mock" else observations()
    start = dt - timedelta(minutes=lookback_minutes)
    if start < source.start:
        raise ToolInputError("起报前实况数据不足，请缩短回溯时长或选择稍晚的起报时间。")
    meta = dict(meta, lookback_minutes=lookback_minutes, top_n=top_n)
    grid = query_grid_probability(time, forecast=forecast)
    rank = rank_risk_lines(time, 20 if line_id else top_n, forecast=forecast)
    strikes = query_lightning(start.isoformat(), dt.isoformat())
    results = [grid, rank, strikes]
    if line_id:
        results.append(assess_line_risk(line_id, time, forecast=forecast))
        results.append(query_grid_probability(time, line_id=line_id, forecast=forecast))
        results.append(query_lightning(start.isoformat(), dt.isoformat(), line_id))
    for level in REPORT_PRIORITIES:
        result = execute_tool("search_measures", {"risk_level": level, "top_k": 1})
        if not result["ok"]:
            # Only a genuinely unavailable library allows a report without measures.
            try:
                library()
            except DataError:
                break
            raise DataError("措施证据校验失败，已停止生成报告。")
        results.append(result)
    if not meta["is_mock"] and results[-1]["tool"] == "search_measures":
        blue = execute_tool("search_measures", {"risk_level": "蓝", "query": "M007", "top_k": 1})
        if not blue["ok"]:
            raise DataError("运维巡视措施校验失败。")
        results.append(blue)
    evidence = [{"id": f"E{i}", **result} for i, result in enumerate(results, 1)]
    sources = sorted({src for ev in evidence for src in ev["sources"]})
    md = summaries.report_markdown(meta, evidence)
    from agent.warning_report import fingerprint, make_report

    view = make_report(dict(meta, line_id=line_id), evidence)
    return (
        dict(
            meta,
            line_id=line_id,
            markdown=md,
            evidence=evidence,
            top_line=rank["data"]["rank"][0],
            report_id=fingerprint(view),
            references=view["refs"],
        ),
        md,
        sources,
    )
