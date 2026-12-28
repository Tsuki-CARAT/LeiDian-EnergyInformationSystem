"""Bind independent corridor observations and line decisions before collecting slots."""

import re
from datetime import timedelta

from agent import local_forecasts
from agent.data_provider import MAX_CELL_ID, ToolInputError, align, observations, parse_time
from agent.forecast import HEAD_COUNTS, validity
from agent.observation_requests import LINE, normalize_question
from agent.planner import Plan, make_plan, parse_cell, parse_line, requests_current

REQUEST_KEY = "composite_request"
OBS = re.compile(r"实况|实测|历史落雷|观测|落雷(?!概率|风险)")
RISK = re.compile(r"风险|研判|预测|预报|概率|报告|措施|防雷建议|值守")
RANK = re.compile(r"排行|排名|排序|重点值守|哪些线路")
MEASURES = re.compile(r"措施|防雷建议")
BREAK = re.compile(
    r"[，,；;。！？\n]+|同时(?!段)|另外|并且|然后|接着|以及|[再并](?=查|研判|预测|分析|生成|给)"
)
AMBIGUOUS = "请分别写明实况走廊和风险研判线路，措施和报告请注明所属线路。"


def _split(text):
    """Split at a role boundary, not at every comma or repeated report target."""
    if not (OBS.search(text) and RISK.search(text)):
        return None
    if re.search(r"对比|比较|比一比|分别研判", text):
        return None
    ambiguous = False
    for sep in BREAK.finditer(text):
        left, right = text[: sep.start()].strip(), text[sep.end() :].strip(" ，,；;。")
        for obs, risk in ((left, right), (right, left)):
            if not OBS.search(obs) or RISK.search(obs) or not RISK.search(risk):
                continue
            if not (LINE.search(obs) or "全域" in obs):
                continue
            if not (
                LINE.search(risk) or RANK.search(risk) or re.search(r"(?:格点|网格)\s*\d", risk)
            ):
                continue
            # Keep a joint observation/forecast request on its existing path.
            if re.search("结合|基于|依据", obs) and "起报前" in obs:
                continue
            if len(set(LINE.findall(obs))) > 1 or len(set(LINE.findall(risk))) > 1:
                ambiguous = True
                continue
            a, b = parse_line(obs), parse_line(risk)
            if (a and "全域" in obs) or (b and re.search("全网|全域", risk)):
                raise ToolInputError(AMBIGUOUS)
            if any(line and line not in observations().lines for line in (a, b)):
                raise ToolInputError("线路编号不在本地台账中，请核对实况和预测线路。")
            report, measures = "报告" in risk, bool(MEASURES.search(risk))
            cell = parse_cell(risk)
            if cell is not None and (type(cell) is not int or not 0 <= cell <= MAX_CELL_ID or b):
                raise ToolInputError("请单独注明有效的预测格点编号。")
            if RANK.search(risk) and not b:
                kind = "rank"
            elif cell is not None or ("概率" in risk and "风险" not in risk):
                kind = "grid"
            elif report:
                kind = "report"
            elif measures and not re.search("预测|研判|风险|预报|未来", risk):
                kind = "measures"
            else:
                kind = "line"
            if kind in ("grid", "rank") and (measures or report):
                raise ToolInputError(AMBIGUOUS)
            if not b and cell is None and kind != "rank":
                raise ToolInputError(AMBIGUOUS)
            return dict(
                history_line=a or "全域",
                forecast_line=b,
                kind=kind,
                cell_id=cell,
                history_query=obs,
                measures=measures,
                report=report,
            ), risk
    if ambiguous:
        raise ToolInputError(AMBIGUOUS)
    return None


def _wait(plan, spec, stage):
    # Only the active task occupies the regular time/line slots. The other task
    # cannot lend its time, head or duration to an unqualified follow-up.
    plan.context[REQUEST_KEY] = dict(spec, stage=stage)
    return plan


def _forecast(text, prior, spec):
    line = spec.get("forecast_line")
    report = spec["report"]
    intent = spec["kind"]
    if intent == "measures":
        spec["measure_query"] = text
        return _history(spec.pop("history_query"), {}, spec)
    # A standalone search has lower precedence than the explicit risk task.
    if not report:
        text = MEASURES.sub("", text)
    plan = make_plan(text, prior, continuation=True)
    if plan.refuse:
        return _wait(plan, spec, "forecast")
    ctx = plan.context
    if (
        ctx.get("intent") != intent
        or ctx.get("line_id") != line
        or ctx.get("cell_id") != spec.get("cell_id")
    ):
        ctx = prior.copy() or dict(intent=intent, line_id=line, cell_id=spec.get("cell_id"))
        plan = Plan(
            ctx,
            [],
            plan.prompt or "请补充预测起报时间和预测时段。",
            prompt_reason="lookback" if ctx.get("pending_lookback") else "invalid",
        )
    if report:
        ctx["decision_tasks"] = ["report"] + (["measures"] if spec["measures"] else [])
    if plan.prompt and plan.prompt_reason != "lookback":
        return _wait(plan, spec, "forecast")
    product, head = ctx.get("product"), ctx.get("head")
    if not product or not head or not ctx.get("time"):
        return _wait(Plan(ctx, [], "请补充预测起报时间和预测时段。"), spec, "forecast")
    issue = parse_time(ctx["time"])
    ranges, errors = local_forecasts.validated_ranges()
    if (
        errors
        or issue != align(issue)
        or not any(
            r["product"] == product
            and r["head"] == head
            and parse_time(r["start"]) <= issue < parse_time(r["end_exclusive"])
            for r in ranges
        )
    ):
        for key in ("time", "valid_start", "valid_end", "pending_lookback"):
            ctx.pop(key, None)
        return _wait(
            Plan(
                ctx,
                [],
                "该起报时刻没有可用预测，请重新选择。",
                missing=("time",),
                prompt_reason="bad_time",
            ),
            spec,
            "forecast",
        )
    if report:
        duration = -ctx.get("observation_minutes", 0)
        if duration <= 0 or issue - timedelta(minutes=duration) < observations().start:
            ctx.pop("observation_minutes", None)
            ctx["pending_lookback"] = True
            question = (
                f"{line} 预警报告需要统计起报前多久的实况落雷？"
                if not duration
                else f"{line} 报告回看范围越界，请缩短回看时长。"
            )
            return _wait(Plan(ctx, [], question, prompt_reason="lookback"), spec, "forecast")
        spec["lookback"] = duration
    spec.update(forecast_time=issue.isoformat(), product=product, head=head)
    if ctx.get("result_limit"):
        spec["limit"] = ctx["result_limit"]
    # Always resolve the independent observation request in an empty time context.
    # Even on the same feeder a report lookback is not an observation selection.
    return _history(spec.pop("history_query"), {}, spec)


def _history(text, prior, spec):
    line = None if spec["history_line"] == "全域" else spec["history_line"]
    scope = "line" if line else "area"
    label = line + " 走廊" if line else "全域"
    history = make_plan(text, prior, continuation=True)
    if history.refuse:
        return _wait(history, spec, "history")
    if history.context.get("intent") != "lightning" or history.context.get("line_id") != line:
        ctx = prior.copy() or dict(intent="lightning", line_id=line, pending_scope=scope)
        reason = (
            "duration" if ctx.get("start_time") else "cutoff" if ctx.get("end_time") else "bad_time"
        )
        history = Plan(
            ctx, [], history.prompt or f"请确认 {label}实况的起止时间。", prompt_reason=reason
        )
    if history.prompt:
        return _wait(history, spec, "history")
    if len(history.steps) != 1 or history.steps[0][0] != "query_lightning":
        raise ToolInputError(AMBIGUOUS)
    args = history.steps[0][1]
    if args.get("line_id") != line:
        raise ToolInputError(AMBIGUOUS)
    start, end = (parse_time(args[k]) for k in ("start_time", "end_time"))
    src = observations()
    if not src.start <= start < end <= src.end:
        ctx = dict(intent="lightning", line_id=line, pending_scope=scope)
        return _wait(
            Plan(
                ctx,
                [],
                f"{label}实况时段无效或越界，请重新输入起止时间。",
                prompt_reason="bad_time",
            ),
            spec,
            "history",
        )
    args.update(start_time=start.isoformat(), end_time=end.isoformat())
    return _assemble(spec, args)


def _assemble(spec, observed):
    # Revalidate the inactive forecast after every round trip through the browser.
    kind, line = spec["kind"], spec.get("forecast_line")
    steps = [("query_lightning", observed)]
    if kind == "measures":
        measures = make_plan(spec["measure_query"], {})
        if (
            not line
            or [n for n, _ in measures.steps] != ["search_measures"]
            or measures.steps[0][1].get("line_id") != line
        ):
            raise ToolInputError(AMBIGUOUS)
        return Plan(measures.context, steps + measures.steps, action="composite_risk")
    issue = parse_time(spec["forecast_time"])
    product, head = spec["product"], spec["head"]
    if product not in HEAD_COUNTS or issue != align(issue):
        raise ToolInputError("请重新指定有效的预测产品及起报时间。")
    window = validity(issue.isoformat(), product, head)
    forecast = dict(product=product, head=head)
    args = dict(time=issue.isoformat(), line_id=line, forecast=forecast)
    context = dict(intent=kind, line_id=line, time=args["time"], **forecast, **window)
    limit = {"top_n": spec["limit"]} if spec.get("limit") else {}
    if kind == "rank":
        steps.append(("rank_risk_lines", dict(time=args["time"], forecast=forecast, **limit)))
        return Plan(context, steps, action="composite_risk")
    if kind == "grid":
        cell = spec.get("cell_id")
        if (cell is None) == (line is None):
            raise ToolInputError(AMBIGUOUS)
        context["cell_id"] = cell
        steps.append(("query_grid_probability", dict(args, cell_id=cell, **limit)))
        return Plan(context, steps, action="composite_risk")
    if not line:
        raise ToolInputError(AMBIGUOUS)
    steps.append(("assess_line_risk", args))
    extra = {}
    if spec["report"]:
        n = spec.get("lookback")
        if type(n) is not int or n <= 0 or n > (issue - observations().start).total_seconds() // 60:
            raise ToolInputError("报告回看时长无效，请重新确认。")
        extra["lookback_minutes"] = n
        context.update(intent="report", observation_minutes=-n)
    if spec["measures"]:
        steps.append(
            (
                "search_measures",
                dict(
                    line_id=line,
                    as_of=args["time"],
                    forecast=forecast,
                    query=None,
                    top_k=3,
                    **extra,
                ),
            )
        )
    if spec["report"]:
        steps.extend(
            [("get_data_capabilities", {}), ("build_report", dict(args, **extra, **limit))]
        )
    return Plan(
        context,
        steps,
        action="composite_report" if spec["report"] else "composite_risk",
        targets=(spec["history_line"], line),
    )


def plan(query, previous):
    text = normalize_question(query.strip())
    try:
        if split := _split(text):
            spec, risk = split
            return _forecast(risk, {}, spec)
        if not previous.get(REQUEST_KEY) or requests_current(text):
            return None
        prior = previous.copy()
        spec = prior.pop(REQUEST_KEY).copy()
        spec.setdefault("kind", "report" if spec["report"] else "line")
        if spec["history_line"] != "全域" and spec["history_line"] not in observations().lines:
            raise ToolInputError(AMBIGUOUS)
        if spec.get("forecast_line") and spec["forecast_line"] not in observations().lines:
            raise ToolInputError(AMBIGUOUS)
        if spec.get("stage") == "history":
            return _history(text, prior, spec)
        if spec.get("stage") == "forecast":
            return _forecast(text, prior, spec)
        raise ToolInputError("原复合追问已失效，请重新提交完整问题。")
    except (ToolInputError, KeyError, TypeError, OverflowError) as exc:
        return Plan(
            {},
            [],
            str(exc) if isinstance(exc, ToolInputError) else AMBIGUOUS,
            prompt_reason="multiple",
        )


def describe(payload, spec):
    """Make the task of each picker explicit, including the per-field UI cards."""
    history = spec["history_line"]
    forecast = spec.get("forecast_line") or (
        "全网" if spec.get("kind") == "rank" else f"格点 {spec.get('cell_id')}"
    )
    kind = spec.get("kind")
    tasks = (
        [] if kind == "measures" else [{"rank": "风险排行", "grid": "落雷概率"}.get(kind, "风险")]
    )
    if spec["measures"]:
        tasks.append("措施")
    if spec["report"]:
        tasks.append("报告")
    summary = (
        "全域实况" if history == "全域" else f"{history} 走廊实况"
    ) + f"　·　{forecast} {'、'.join(tasks)}"
    active = history if spec["stage"] == "history" else forecast
    for card in [payload, *payload.get("questions", [])]:
        question = card.get("question", payload["prompt"])
        if active not in question:
            card["question"] = f"{active} {question}"
        detail = card.get("detail", "")
        card["detail"] = summary + (f"　|　{detail}" if detail and detail != active else "")


def answer(evidence):
    from agent.data_provider import usage_note
    from agent.warning_report import chat_text, make_report

    by_tool = {item["tool"]: item for item in evidence}
    history = by_tool["query_lightning"]
    history_line = history["data"].get("line_id")
    title = f"{history_line} 走廊" if history_line else "全域"
    parts = [f"## {title}实况落雷", history["summary"]]
    if risk := by_tool.get("assess_line_risk"):
        label = {"1h_3h": "短临风险", "1h_24": "逐小时风险", "3h_8": "三小时分段风险"}
        parts.extend(
            [f"## {risk['data']['line_id']} {label[risk['data']['product']]}", risk["summary"]]
        )
    if rank := by_tool.get("rank_risk_lines"):
        parts.extend(["## 全网线路风险排行", rank["summary"]])
    if grid := by_tool.get("query_grid_probability"):
        parts.extend(["## 格点落雷概率", grid["summary"]])
    if measures := by_tool.get("search_measures"):
        line = measures["query"]["line_id"]
        parts.extend([f"## {line} 防雷措施建议", measures["summary"]])
    if report := by_tool.get("build_report"):
        data = report["data"]
        parts.extend(["---", chat_text(make_report(data, data["evidence"]))])
    else:
        parts.append(usage_note())
    return "\n\n".join(parts)
