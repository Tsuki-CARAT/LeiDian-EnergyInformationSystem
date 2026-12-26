"""Seven typed, deterministic M6 tools. Only execute_tool is exposed to the graph."""

import csv
from collections import Counter
from datetime import timedelta
from functools import wraps
from inspect import signature
from typing import Annotated, Literal, get_type_hints

from pydantic import ConfigDict, Field, ValidationError, create_model

from agent.data_provider import (
    LIMIT,
    MAX_CELL_ID,
    SAMPLE,
    STEP,
    TOWERS,
    DataError,
    ToolInputError,
    align,
    data_dir,
    index_at,
    observations,
    parse_time,
    provider,
    usage_note,
)
from agent.evidence import valid_result
from agent.forecast import HEAD_COUNTS, Selection, validity

Top = Annotated[int, Field(ge=1, le=20)]
Text = Annotated[str, Field(min_length=1, max_length=100)]
Cell = Annotated[int, Field(ge=0, le=MAX_CELL_ID)]
Level = Literal["红", "橙", "黄", "蓝"]
CORE_TOOLS = {}
TOOL_SCHEMAS = {}
RISK_NOTE = "按额外合成杆塔表逐塔聚合，风险分不是跳闸概率。"
PRODUCT_NOTE = "共享帧未指定预测头，不能推断具体预报时段。"
MEASURES = ["measures_library.csv", "regulations_index.csv"]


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
                    "line_id": "请提供有效线路编号。",
                    "risk_level": "等级仅支持红、橙、黄、蓝。",
                }
                raise ToolInputError(reasons.get(field, "工具参数缺失或不符合接口规范。")) from None
            except TypeError:
                raise ToolInputError("工具参数不符合接口规范。") from None
            data, summary, sources, notes = func(**query)
            return dict(
                ok=True,
                tool=name,
                query=query,
                data=data,
                sources=sources,
                caveats=[usage_note(), *notes],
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
    except Exception:
        return {"ok": False, "tool": tool, "error": "工具执行失败，请检查本地数据和配置。"}


FIXTURE = "synthetic:forecast-v1"


def prediction(time, forecast):
    # Always check the configured provider first. Local mode cannot use fixtures.
    src = provider()
    dt = parse_time(time)
    frame = index_at(dt)
    meta = dict(
        requested_time=time, frame_time=align(dt).isoformat(), product=src.product, is_mock=True
    )
    if forecast is None:
        return meta, src.probs, SAMPLE, PRODUCT_NOTE
    window = validity(time, **forecast)
    meta.update(forecast, **window, model_version=FIXTURE)
    # Separate deterministic test field. No model output or future observations.
    seed = {"1h_24": 7, "3h_8": 43, "1h_3h": 79}[meta["product"]] + frame * 11 + meta["head"] * 17
    probs = tuple(((i * 31 + seed) % 101) / 100 for i in range(MAX_CELL_ID + 1))
    note = (
        f"独立合成测试场 {meta['product']} 第 {meta['head']} 头，"
        f"有效窗口 [{meta['valid_start']}, {meta['valid_end']})，仅验证流程。"
    )
    return meta, probs, FIXTURE, note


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
    start_time: Text, end_time: Text | None = None, line_id: Text | None = None, top_n: Top = 5
):
    """查询左闭右开事件窗口，默认一小时，可按线路走廊去重筛选。"""
    src = observations()
    start = parse_time(start_time)
    if not src.start <= start < src.end:
        raise ToolInputError("开始时间越界，请核对可用历史时段。")
    end = parse_time(end_time) if end_time is not None else start + timedelta(hours=1)
    if end <= start or end - start > timedelta(hours=24):
        raise ToolInputError("结束时间必须晚于开始时间，单次查询跨度不能超过 24 小时。")
    if end > src.end:
        raise ToolInputError("结束时间越界，请核对可用历史时段。")

    cells = set(src.line(line_id)["cells"]) if line_id else None
    first = align(start)
    counts = Counter()
    frames = []
    cur = first
    while cur < end:
        frames.append(
            dict(
                frame_time=cur.isoformat(),
                count=0,
                max_abs_ka=None,
                positive=None if src.is_mock else 0,
                negative=None if src.is_mock else 0,
            )
        )
        cur += STEP
    for event in src.events(start, end):
        cell = event["cell_id"]
        if cells is not None and cell not in cells:
            continue
        counts[cell] += 1
        frame = frames[(event["event_time"] - first) // STEP]
        frame["count"] += 1
        if not src.is_mock:
            current = event["current_ka"]
            frame["max_abs_ka"] = max(frame["max_abs_ka"] or 0, abs(current))
            frame["positive"] += int(current > 0)
            frame["negative"] += int(current < 0)

    peak = max((f["max_abs_ka"] for f in frames if f["max_abs_ka"] is not None), default=None)
    positive = None if src.is_mock else sum(f["positive"] for f in frames)
    negative = None if src.is_mock else sum(f["negative"] for f in frames)
    best = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:top_n]
    data = dict(
        requested_time=start_time,
        frame_time=first.isoformat(),
        product=src.product,
        is_mock=src.is_mock,
        data_version=src.version,
        line_id=line_id,
        start_time=start.isoformat(),
        end_time=end.isoformat(),
        total_strokes=counts.total(),
        active_cells=len(counts),
        max_current_ka=peak,
        current_unit="kA",
        positive=positive,
        negative=negative,
        frames=frames,
        hotspots=[dict(cell_id=k, count=v) for k, v in best],
    )
    summary = (
        f"{line_id or '全域'} 北京时间 [{start.isoformat(' ')}, {end.isoformat(' ')}) "
        f"{'模拟' if src.is_mock else '入格'}落雷 {counts.total()} 次，活跃格 {len(counts)} 个。"
    )
    notes = ["按事件时间左闭右开统计，走廊按杆塔所在格去重。"]
    if src.is_mock:
        notes.append("样例没有雷电流，强度及极性不可用。")
    else:
        summary += f"正闪 {positive} 次，负闪 {negative} 次。"
        summary += f"最大绝对电流 {peak:g} kA。" if peak is not None else "无落雷，无电流峰值。"
        if best:
            summary += (
                "热点格点（编号与次数）" + "、".join(f"{k}（{v} 次）" for k, v in best) + "。"
            )
    return data, summary, list(src.sources if line_id else src.sources[:1]), notes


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
    threshold: Annotated[float, Field(ge=0, le=1)] = 0.2,
    forecast: Selection | None = None,
):
    """查询模拟格点概率。阈值仅供演示，线路和单格点二选一。"""
    meta, probs, source, note = prediction(time, forecast)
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
    scope = line_id or (f"格点 {cell_id}" if cell_id is not None else "全域")
    summary = (
        f"{meta['frame_time']} {scope}模拟概率均值 {data['prob_mean']:.4%}，"
        f"最大 {data['prob_max']:.2%}（格点 {best[0][0]}）。"
    )
    return data, summary, [source] + ([TOWERS] if line_id else []), [note, "阈值仅供演示。"]


def risk_level(score):
    return "红" if score >= 0.5 else "橙" if score >= 0.35 else "黄" if score >= 0.2 else "蓝"


def line_result(line_id, probs):
    src = provider()
    line = src.line(line_id)
    values = [probs[c] for c in line["cells"]]
    mean = sum(values) / len(values)
    score = mean * (line["voltage_kv"] / 10) * (1 + min(line["historical_fault_count"], 5) * 0.04)
    level = risk_level(score)
    exposed = sum(v >= 0.35 for v in values)
    return dict(
        line_id=line_id,
        risk_score=score,
        risk_level=level,
        exposed_towers=exposed,
        tower_count=len(values),
        tower_prob_mean=mean,
        verdict=f"{line_id} 模拟走廊风险{level}色，风险分 {score:.4f}，暴露杆塔 {exposed}/{len(values)} 基。",
    )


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
    """按 M4 公式在合成杆塔上演示线路风险。"""
    meta, probs, source, note = prediction(time, forecast)
    data = {**meta, **line_result(line_id, probs)}
    return (
        data,
        data["frame_time"] + " " + data["verdict"],
        [source, TOWERS],
        [RISK_NOTE, note],
    )


@register({"rank": "array", "level_distribution": "object"})
def rank_risk_lines(time: Text, top_n: Top = 5, forecast: Selection | None = None):
    """按未取整风险分排序，等级分布覆盖全部模拟线路。"""
    meta, probs, source, note = prediction(time, forecast)
    rows = sorted(
        (line_result(line, probs) for line in provider().lines),
        key=lambda v: (-v["risk_score"], v["line_id"]),
    )
    dist = {level: sum(r["risk_level"] == level for r in rows) for level in "红橙黄蓝"}
    data = dict(meta, rank=rows[:top_n], level_distribution=dist)
    summary = (
        "、".join(f"{k} {v} 条" for k, v in dist.items())
        + "。"
        + " ".join(r["verdict"] for r in rows[:top_n])
    )
    return data, meta["frame_time"] + " " + summary, [source, TOWERS], [RISK_NOTE, note]


def library():
    location = data_dir()
    tables = []
    for filename, keys in zip(
        MEASURES,
        [
            {
                "measure_id",
                "category",
                "citation",
                "priority",
                "applicable_voltage",
                "measure_text",
            },
            {"reg_id", "code", "title"},
        ],
    ):
        try:
            with (location / filename).open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            if not rows or not all(all(row.get(k) for k in keys) for row in rows):
                raise ValueError()
            tables.append(rows)
        except (OSError, ValueError, csv.Error):
            raise DataError(f"措施库数据不可用，请检查 {filename}。") from None
    return tables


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
    measures, regs = library()
    selected = []
    for row in measures:
        if "10kV" not in row["applicable_voltage"].split("/"):
            continue
        if query and not any(
            query.casefold() in row[key].casefold()
            for key in ("measure_id", "category", "measure_text", "citation")
        ):
            continue
        cite = row["citation"]
        if not row["priority"].isdigit():
            raise DataError("措施库优先级无效。")
        priority = int(row["priority"])
        if risk_level and priority > {"红": 1, "橙": 2, "黄": 3, "蓝": 3}[risk_level]:
            continue
        refs = [r["reg_id"] for r in regs if r["code"] in cite or r["title"] in cite]
        selected.append(
            dict(
                measure_id=row["measure_id"],
                measure_text=row["measure_text"],
                citation=cite,
                priority=priority,
                reg_ids=refs,
            )
        )
    items = sorted(selected, key=lambda x: (x["priority"], x["measure_id"]))[:top_k]
    summary = "\n".join(f"{r['measure_id']} {r['measure_text']}〔{r['citation']}〕" for r in items)
    return (
        {"items": items},
        summary or "未检索到匹配措施。",
        MEASURES,
        ["本地教学措施，按优先级筛选，须专业复核。"],
    )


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
    if src.is_mock:
        tools.extend(
            ["query_grid_probability", "assess_line_risk", "rank_risk_lines", "build_report"]
        )
    else:
        unsupported.extend(["格点预测", "线路风险", "线路排行", "预警报告"])
    if available:
        supported.append("本地措施检索")
        tools.append("search_measures")
    data = dict(
        registered_products=[src.product] if src.is_mock else [],
        synthetic_heads=HEAD_COUNTS.copy() if src.is_mock else {},
        schema_version=src.version if src.is_mock else None,
        data_version=src.version,
        available_tools=tools,
        is_mock=src.is_mock,
        time=dict(start=src.start.isoformat(), end_exclusive=src.end.isoformat(), step_minutes=15),
        line_ids=sorted(src.lines),
        supported=supported,
        unsupported=unsupported,
    )
    summary = (
        f"北京时间 [{src.start:%Y-%m-%d}, {src.end:%Y-%m-%d})，"
        f"数据版本 {src.version}，可查询" + "、".join(supported) + "。"
    )
    notes = (
        [PRODUCT_NOTE, "显式选择产品和预测头时仅使用独立合成测试场。"]
        if src.is_mock
        else ["当前仅接入历史观测，未接入预测和风险表。"]
    )
    return data, summary, list(src.sources) + (MEASURES if available else []), notes


@register({"markdown": "string", "evidence": "array", "top_line": "object"})
def build_report(
    time: Text, top_n: Top = 3, forecast: Selection | None = None, line_id: Text | None = None
):
    """使用工具观测生成五段式模拟预警，缺失知识库时保留缺项。"""
    meta, _, _, note = prediction(time, forecast)
    dt = align(parse_time(time))
    if dt - provider().start < timedelta(hours=1):
        raise ToolInputError("起报前一小时数据不足，请选择 01:00 或之后的时刻。")
    grid = query_grid_probability(time, forecast=forecast)
    rank = rank_risk_lines(time, top_n, forecast=forecast)
    strikes = query_lightning((dt - timedelta(hours=1)).isoformat(), dt.isoformat())
    evidence = []

    def cite(result):
        tag = f"E{len(evidence) + 1}"
        evidence.append({"id": tag, **result})
        return f"[{tag}]"

    g, r, s = map(cite, (grid, rank, strikes))
    focus = ""
    if line_id:
        risk = assess_line_risk(line_id, time, forecast=forecast)
        focus = f"关注线路 {risk['data']['verdict']} {cite(risk)}\n\n"
    rows = rank["data"]["rank"]
    table = ["|线路|风险分|等级|暴露/总基数|", "|---|---:|---|---:|"]
    table.extend(
        f"|{i['line_id']}|{i['risk_score']:.4f}|{i['risk_level']}|{i['exposed_towers']}/{i['tower_count']}|"
        for i in rows
    )
    recommendations = []
    for level, keyword in (("红", "避雷器"), ("橙", "接地"), ("黄", "巡视")):
        result = execute_tool(
            "search_measures", {"risk_level": level, "query": keyword, "top_k": 1}
        )
        if not result["ok"]:
            recommendations.append("本地措施库不可用，暂不提供建议。")
            break
        recommendations.append(f"- {level}色参考 {cite(result)} {result['summary']}")
    sources = sorted({src for ev in evidence for src in ev["sources"]})
    mapping = "\n".join(
        f"- [{ev['id']}] {ev['tool']} → {', '.join(ev['sources'])}" for ev in evidence
    )
    md = "\n\n".join(
        [
            "## 一、概况",
            f"教学模拟 · {meta['frame_time']} · {meta['product']} · 接口 {provider().version} · 65×71 格。{note} {g}",
            f"线路红、橙、黄下限分别为 0.50、0.35、0.20，其余蓝。暴露阈值 0.35。{r}",
            "## 二、风险研判",
            f"{grid['summary']} {g}\n\n{rank['summary']} {r}\n\n起报前一小时 {strikes['summary']} {s}",
            "## 三、重点线路",
            f"逐塔取格点概率后求均值，乘以电压与历史故障系数。{r}",
            focus + "\n".join(table),
            "## 四、措施建议",
            "按演示关键词检索通用条目，等级与关键词的搭配仅供联调，不代表已触发告警或正式作业规范。",
            "\n".join(recommendations),
            "## 五、说明",
            LIMIT + RISK_NOTE,
            mapping,
        ]
    )
    return (
        dict(meta, line_id=line_id, markdown=md, evidence=evidence, top_line=rows[0]),
        md,
        sources,
        [note, RISK_NOTE],
    )
