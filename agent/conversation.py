"""Bounded, immutable local references for follow-ups. No tool facts come from the browser."""

import re
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import timedelta
from threading import Lock
from time import monotonic
from uuid import uuid4

from agent import local_forecasts, local_observations
from agent.data_provider import (
    HISTORY_MINUTES,
    ToolInputError,
    align,
    data_dir,
    observations,
    parse_time,
    usage_note,
)
from agent.durations import number
from agent.evidence import PREDICTIONS, field_key
from agent.forecast import HEAD, HORIZON, PRODUCT, forecast_args
from agent.observation_edits import is_revision
from agent.observation_requests import normalize_question
from agent.planner import (
    FORECAST_INTENTS,
    LINE,
    NEW_TIME,
    TIME,
    Plan,
    asks_about_time,
    issue_reply,
    make_plan,
    requests_current,
    starts_request,
    window_plan,
)
from agent.turn_output import analysis, clarification, compact_answer, forecast_label


@dataclass(frozen=True)
class Memory:
    key: tuple = ()
    ranking: tuple = ()
    lines: tuple = ()
    strikes: tuple = ()
    group: tuple = ()


_cache = OrderedDict()
_lock = Lock()
LIFETIME = 3600
LIMIT = 512


def scope():
    directory = data_dir()
    return directory, local_observations._signature(directory), local_forecasts.root()


def recall(context):
    token = context.get("memory_id")
    if not token:
        return Memory()
    with _lock:
        entry = _cache.get(token)
    if entry and monotonic() < entry[0] and scope() == entry[1]:
        return entry[2]
    return Memory()


def save(memory):
    token = uuid4().hex
    now = monotonic()
    with _lock:
        while _cache and (len(_cache) >= LIMIT or next(iter(_cache.values()))[0] <= now):
            _cache.popitem(last=False)
        _cache[token] = (now + LIFETIME, scope(), memory)
    return token


def same_frame(memory, context):
    if not memory.key or not context.get("time"):
        return False
    try:
        return memory.key[1:4] == (
            align(parse_time(context["time"])).isoformat(),
            context.get("product"),
            context.get("head"),
        )
    except ToolInputError:
        return False


def remember(memory, evidence, plan):
    """Only a successful, verified turn can advance a conversation snapshot."""
    field = next((e["data"] for e in evidence if e["tool"] in PREDICTIONS), None)
    if field is None:
        return memory
    key = field_key(field)
    if memory.key != key:
        memory = Memory(key=key)
    memory = replace(memory, group=plan.targets if plan.action in ("compare", "summary") else ())
    if plan.action == "compare":
        # Keep the primary line most recent. Both rows came from the new verified field.
        prior = tuple(x for x in memory.lines if x not in plan.targets)
        memory = replace(memory, lines=(*prior, *reversed(plan.targets))[-20:])
    for item in evidence:
        name, data = item["tool"], item["data"]
        if name == "build_report":
            memory = remember(memory, data["evidence"], plan)
        if name == "rank_risk_lines" and plan.action not in ("compare", "summary", "explain"):
            memory = replace(
                memory, ranking=tuple((r["line_id"], r["risk_score"]) for r in data["rank"])
            )
        if name == "assess_line_risk":
            line = data["line_id"]
            recent = tuple(x for x in memory.lines if x != line) + (line,)
            memory = replace(memory, lines=recent[-20:])
        if (
            name == "query_lightning"
            and data.get("line_id")
            and data["end_time"] == field["frame_time"]
        ):
            entry = (
                data["line_id"],
                data["start_time"],
                data["end_time"],
                data["total_strokes"],
                tuple(item["sources"]),
            )
            memory = replace(
                memory, strikes=tuple(x for x in memory.strikes if x[0] != entry[0]) + (entry,)
            )
    return memory


# Explicit movement only. A duration like “未来3小时” remains a forecast horizon.
MOVE = re.compile(
    r"(?P<dir>往后|向后|后移|推后|推迟|延后|往前|向前|前移|提前|倒退|回退)"
    r"(?:再)?(?:推|移|调|挪|看)?(?:动)?(?P<n>半|一刻钟|[一二两三四五六七八九十]+|\d{1,4})(?P<unit>个?小时|分钟|帧|刻钟|天|周)?"
)
CHANGE = re.compile(
    r"(?:换|换成|切换|改看|改查|看看|查查)(?:一?下)?(?:另|别的|其他|下一|一)(?:外)?(?:一)?条(?:线|线路|馈线|走廊)|换个(?:线路|馈线)"
)
FIRST = re.compile(
    r"(?:风险(?:分|评分)?(?:最[高大]|排第[一1])|排名第[一1]|排行第[一1]|排在第[一1]|排第一|榜首|首位|第一名|最高的那条)"
)
WHY = re.compile(r"为什么|为何|原因|依据|怎么(?:算|计算|得出)|如何计算|解释")
COMPARE = re.compile(r"对比|比较|相比|比一比|相差|差多少|哪个更高|哪条更高")
SUMMARY = re.compile(r"汇总|总结|制表|表格|列成表|整理成表")


def shift(text, previous):
    match = MOVE.search(text)
    if match:
        n, unit = match["n"], match["unit"]
        sign = -1 if match["dir"] in ("往前", "向前", "前移", "提前", "倒退", "回退") else 1
        if n == "半" and unit in ("小时", "个小时"):
            minutes = 30
        elif n == "一刻钟":
            minutes = 15
        elif unit:
            minutes = (
                number(n)
                * {
                    "天": 1440,
                    "周": 10080,
                    "小时": 60,
                    "个小时": 60,
                    "分钟": 1,
                    "帧": 15,
                    "刻钟": 15,
                }[unit]
            )
        else:
            raise ValueError
    else:
        sign = -1 if "上一帧" in text else 1
        minutes = 15
    if not minutes or minutes % 15 or minutes > HISTORY_MINUTES:
        raise ValueError
    delta = sign * timedelta(minutes=minutes)
    if previous.get("intent") == "lightning" and previous.get("observation_windows"):
        rows = [dict(r) for r in previous["observation_windows"]]
        for row in rows:
            for key in ("time", "end_time"):
                if row.get(key):
                    row[key] = (parse_time(row[key]) + delta).isoformat()
        return window_plan(rows)
    if not previous.get("time") or not previous.get("intent"):
        return Plan({}, [], "请先指定原来的查询时刻和查询内容。")
    if previous["intent"] == "lightning":
        start = parse_time(previous["start_time"]) + delta
        end = parse_time(previous["end_time"]) + delta
        source = observations()
        if start < source.start or end > source.end:
            return Plan({}, [], "移动后的实况时段超出观测范围，已保留原时段。")
        line = previous.get("line_id")
        area = "全域和" if previous.get("both_scopes") and line else ""
        return make_plan(
            f"{start.isoformat()} 至 {end.isoformat()} {area}{line or '全域'} 实况落雷", previous
        )
    dt = align(parse_time(previous["time"])) + delta
    if previous.get("head") and previous.get("product"):
        ranges, errors = local_forecasts.validated_ranges()
        if errors or not any(
            row["product"] == previous["product"]
            and row["head"] == previous["head"]
            and parse_time(row["start"]) <= dt < parse_time(row["end_exclusive"])
            for row in ranges
        ):
            return Plan({}, [], f"移动至 {dt:%Y-%m-%d %H:%M} 后没有同产品预测，已保留原条件。")
    return make_plan(dt.isoformat(), previous)


def line_prompt(previous, message, options=()):
    intent = previous.get("intent")
    if intent not in ("joint", "line", "grid", "lightning", "measures"):
        intent = "line"
    scope = {
        k: previous[k]
        for k in ("time", "product", "head", "start_time", "end_time", "observation_minutes")
        if previous.get(k)
    }
    scope.update(intent=intent, line_id=None)
    if intent in ("grid", "lightning"):
        scope["pending_scope"] = "line"
    return Plan(scope, [], message, targets=tuple(options), missing=("line_id",))


def plan_turn(query, previous, current_frame, memory):
    """Use one request boundary for the planner, desk, batch and conversational paths."""
    text = normalize_question(query.strip())
    fresh = (
        not asks_about_time(text, previous)
        and not is_revision(text, previous)
        and starts_request(text, previous)
    )
    prior = {} if fresh else previous
    try:
        resolved = issue_reply(text, prior)
    except ToolInputError as exc:
        return Plan(prior.copy(), [], str(exc), missing=("time",), prompt_reason="bad_time")
    plan = _plan_turn(resolved if resolved != text else query, prior, current_frame, memory)
    # A previous issue may be offered as a choice, never passed as a tool argument.
    reference = previous.get("suggested_time")
    if fresh and previous.get("intent") in FORECAST_INTENTS:
        reference = previous.get("time") or reference
    ctx = plan.context
    if (
        reference
        and plan.prompt
        and ctx.get("intent") in FORECAST_INTENTS
        and not any(ctx.get(k) for k in ("time", "issue_day", "issue_clock", "requested_time"))
        and not requests_current(text)
        and not NEW_TIME.search(text)
    ):
        try:
            ctx["suggested_time"] = parse_time(reference).strftime("%Y-%m-%d %H:%M")
        except ToolInputError:
            pass
    return plan


def _plan_turn(query, previous, current_frame, memory):
    """Keep baseline refusals and parameter validation ahead of conversational shortcuts."""
    from agent.composite_tasks import plan as composite_plan
    from agent.desk_intents import batch_plan, desk_plan

    if previous.get("issue_clock"):
        value = normalize_question(query.strip())
        if previous.get("clock_end") and re.fullmatch(r"\d{4}-\d\d-\d\d[。 ]*", value):
            scope = ("全域和" if previous.get("both_scopes") else "") + (
                previous.get("line_id") or "全域"
            )
            query = f"查询 {value[:10]} {previous['issue_clock']} 至 {previous['clock_end']} {scope}实况落雷"
            previous = {}
        else:
            query = re.sub(
                r"^(\d{4}-\d\d-\d\d)(?![T\d]|\s*\d+:)",
                lambda m: m[1] + " " + previous["issue_clock"].zfill(5) + " ",
                value,
            )
    if composite := composite_plan(query, previous):
        return composite
    base = make_plan(query, previous, current_frame, continuation=True)
    for specialize in (desk_plan, batch_plan):
        if specific := specialize(query, previous, current_frame, base):
            return specific
    if base.context.get("intent") == "rank" and re.search("哪条|哪些|值守", query):
        return base
    if base.action in ("exposure", "lightning_details"):
        return base
    # Only a real conversation knows which observation source is available.
    # Reject an invalid completion before dispatch, keeping its original anchor.
    if (
        previous.get("intent") == "lightning"
        and previous.get("pending_scope")
        and bool(previous.get("start_time")) != bool(previous.get("end_time"))
        and base.steps
        and base.steps[0][0] == "query_lightning"
    ):
        args = base.steps[0][1]
        anchor = previous.get("start_time") or previous["end_time"]
        forward = bool(previous.get("start_time"))
        boundary = args["start_time" if forward else "end_time"]
        try:
            same_anchor = parse_time(boundary) == parse_time(anchor)
        except ToolInputError:
            return base
        if same_anchor:
            src = observations()
            if parse_time(args["start_time"]) < src.start or parse_time(args["end_time"]) > src.end:
                field = "结束" if forward else "开始"
                return Plan(
                    previous.copy(),
                    [],
                    f"所选时段越界。可用观测为 {src.start:%Y-%m-%d %H:%M} 至 {src.end:%Y-%m-%d %H:%M}，请调整{field}时刻。",
                    prompt_reason="duration" if forward else "cutoff",
                )
    text = re.sub(r"\s+", "", query)
    if base.refuse or base.prompt_reason == "unsupported_horizon" or requests_current(query):
        return base
    if base.prompt and not base.context and base.prompt_reason not in ("unknown", "multiple"):
        return base
    if base.context.get("observation_windows"):
        return base
    if TIME.search(query) or PRODUCT.search(query) or HEAD.search(query) or HORIZON.search(query):
        return base
    named = tuple(dict.fromkeys(line.upper() for line in LINE.findall(query)))
    if re.search(r"FDR|MOCK", LINE.sub(" ", query), re.I):
        return base
    memory = memory if same_frame(memory, previous) else Memory()
    if base.context.get("intent") == "report" and ("报告" in text or named):
        group = memory.group or memory.lines
        if (
            not named
            and "全域" not in text
            and len(group) > 1
            and (memory.group or re.search("刚才|上面|上述|这些|刚刚|之前", text))
        ):
            return Plan(
                dict(base.context, line_id=None),
                [],
                "刚才涉及多条线路，请选择本次报告的关注线路。也可以输入“全域报告”。",
                action="report_scope",
                targets=group,
                missing=("line_id",),
            )
        if memory.key and (named or "刚才" in text):
            return replace(base, expected_field=memory.key)
        return base
    if (
        "报告" in text
        or "格点" in text
        or "措施" in text
        or "规程" in text
        or base.context.get("intent") == "measures"
    ):
        return base
    move = MOVE.search(text)
    if not named and (move or re.fullmatch(r"(?:那|再看|看看)?[上下]一帧(?:呢)?[?？。]?", text)):
        try:
            if move and (
                len(MOVE.findall(text)) != 1
                or re.search(r"半|\d|[一二两三四五六七八九十]|分钟|小时", text[move.end() :])
            ):
                raise ValueError
            moved = shift(text, previous)
        except (ValueError, OverflowError, KeyError):
            moved = Plan({}, [], "请指定历史范围内的 15 分钟整数倍偏移，如往后推半小时。")
        if (
            moved.prompt
            and previous.get("time")
            and previous.get("intent") in ("line", "joint", "rank", "grid", "report")
            and previous.get("head")
        ):
            return Plan(
                previous.copy(),
                [],
                moved.prompt + " 可重新选择起报时刻。",
                action="shift_time",
                missing=("time",),
            )
        return moved
    if CHANGE.search(text) and not named:
        return line_prompt(previous, "要改查哪条线路？请从台账选择或直接输入线路编号。")
    first = FIRST.search(text)
    explain = WHY.search(text) and (
        first or "风险" in text or previous.get("intent") in ("line", "joint", "rank", "report")
    )
    pending = (
        previous.get("pending_compare")
        and len(named) == 1
        and not re.search("风险|研判|实况|落雷", text)
    )
    compare = COMPARE.search(text) or pending
    summary = SUMMARY.search(text)
    if not (first or explain or compare or summary):
        if (
            previous.get("intent") == "rank"
            and named
            and not base.prompt
            and base.context.get("intent") == "rank"
            and not re.search("排名|排行|哪些线路|值守", query)
        ):
            return make_plan(query + " 线路风险", previous, continuation=True)
        return base
    if len(named) > 1 and not compare:
        return base
    if not memory.key:
        return Plan(
            {},
            [],
            "缺少可核对的同帧查询记录，请先查询线路风险或重点线路排行。",
            prompt_reason="context_unavailable",
        )
    last = previous.get("line_id")
    top = memory.ranking
    ref = None
    if (
        first
        and not named
        and (not explain or previous.get("intent") == "rank" or not last or "那条" in text)
    ):
        if not top:
            return Plan(
                {},
                [],
                "还没有同一时刻的排行依据，请先查询重点线路排行。",
                prompt_reason="ranking_unavailable",
            )
        ties = [line for line, score in top if score == top[0][1]]
        if len(ties) > 1:
            return line_prompt(previous, "有多条线路并列首位，请选择要研判的线路。", ties)
        ref = ties[0]
    if compare:
        action = "compare"
        if pending:
            targets = tuple(dict.fromkeys((last, *named)))
        else:
            targets = (
                named
                if len(named) > 1
                else tuple(dict.fromkeys((*named, *reversed(memory.lines))))[:2]
            )
        if len(targets) == 1 and last in memory.lines:
            options = tuple(sorted(set(observations().lines) - {last}))
            return Plan(
                dict(previous, pending_compare=True),
                [],
                f"同一预测窗口还缺少另一条线路。请选择与 {last} 对比的线路，两条线路将按同一窗口重新计算。",
                action="compare_scope",
                targets=options,
                missing=("line_id",),
            )
        if len(targets) != 2:
            return Plan({}, [], "请提供两条不同线路，或先在同一时刻连续查询两条线路。")
    elif summary:
        action = "summary"
        targets = memory.lines or tuple(x[0] for x in top)
        if not targets:
            return Plan({}, [], "没有可汇总的线路结果，请先查询线路风险。")
    else:
        line = next(iter(named), None) or ref or last or (top[0][0] if top else None)
        if not line:
            return line_prompt(previous, "请选择需要分析的线路。")
        if not explain:
            plan = make_plan(f"{line} 线路风险", previous, continuation=True)
            return replace(plan, expected_field=memory.key, action="rank_reference")
        action = "explain"
        targets = (line,)
    if any(line not in observations().lines for line in targets):
        return Plan({}, [], "请使用台账中可核对的线路编号。")
    context = {k: previous[k] for k in ("time", "product", "head")}
    context.update(intent="line", line_id=targets[0] if action != "summary" else last)
    if not context["line_id"]:
        context["intent"] = "rank"
    args = {"time": context["time"], "top_n": 20, **forecast_args(context)}
    return Plan(
        context,
        [("rank_risk_lines", args)],
        action=action,
        targets=targets,
        expected_field=memory.key,
    )


def finish(result, state):
    plan, memory = state["plan"], state["memory"]
    previous = {
        k: v
        for k, v in state["previous"].items()
        if k not in ("selected_line", "replay_binding") and v is not None
    }
    outcome = result["outcome"]
    context = result["context"]
    evidence = state["evidence"]
    result.update(action=plan.action or plan.context.get("intent", ""), clarification=None)
    # An unsupported phrase is not a request to start a new conversation.
    if outcome in ("error", "refused", "limit") or (outcome == "clarify" and not plan.context):
        # A failed new request must not restore the previous task on retry.
        fresh_question = (
            outcome == "clarify"
            and not is_revision(state["query"], previous)
            and starts_request(normalize_question(state["query"].strip()), previous)
        )
        context = {} if fresh_question else previous.copy()
    if outcome == "clarify":
        question = state["messages"][-1].content
        payload = clarification(plan, context, question)
        if spec := context.get("composite_request"):
            from agent.composite_tasks import describe

            describe(payload, spec)
        result["clarification"] = payload
        result["resume_context"] = previous
    elif outcome == "answered" and evidence:
        if plan.action in ("compare", "summary", "explain"):
            view, answer = analysis(plan, evidence[-1]["data"], memory)
            result["analysis"] = view
            result["sources"] = sorted(
                set(result["sources"]).union(
                    *(row["observation"]["sources"] for row in view["rows"] if row["observation"])
                )
            )
            result["answer"] = answer + "\n" + usage_note()
        elif plan.action == "exposure":
            row = evidence[-1]["data"]
            result["answer"] = (
                f"{row['line_id']} 暴露杆塔 {row['exposed_towers']}/{row['tower_count']} 基（所在格概率 ≥ 35%）。\n"
                + forecast_label(row)
                + "\n"
                + usage_note()
            )
        elif "desk_answer" in evidence[-1]["data"]:
            result["answer"] = evidence[-1]["data"]["desk_answer"] + "\n\n" + usage_note()
        elif plan.action in ("composite_risk", "composite_report"):
            from agent.composite_tasks import answer as composite_answer

            result["answer"] = composite_answer(evidence)
        elif evidence[-1]["tool"] == "search_measures":
            result["answer"] = evidence[-1]["summary"] + "\n\n" + usage_note()
        elif evidence[-1]["tool"] == "build_report":
            from agent.warning_report import chat_text, make_report

            report = evidence[-1]["data"]
            report_answer = chat_text(make_report(report, report["evidence"]))
            standalone = next((e for e in evidence if e["tool"] == "search_measures"), None)
            if (
                standalone
                and plan.context.get("decision_tasks")
                and "measures" in plan.context["decision_tasks"]
            ):
                result["answer"] = (
                    "## 防雷措施建议\n\n" + standalone["summary"] + "\n\n---\n\n" + report_answer
                )
            else:
                result["answer"] = report_answer
            if plan.action == "batch_report":
                from agent.desk_intents import comparison

                result["answer"] = comparison(plan, evidence) + result["answer"]
        elif result["planner"] == "deepseek" or evidence[-1]["tool"] == "get_data_capabilities":
            answer = compact_answer(evidence, result["rendering"] == "verified_sections")
            result["answer"] = answer + ("\n" + usage_note() if usage_note() not in answer else "")
        if (
            result["planner"] == "rule"
            and "RulePlanner" not in result["answer"]
            and evidence[-1]["tool"] != "build_report"
        ):
            result["answer"] = "【本地数据 · 规则规划器 RulePlanner】\n" + result["answer"]
        updated = remember(memory, evidence, plan)
        if updated != memory:
            context["memory_id"] = save(updated)
        if not context and previous:
            context = previous.copy()
    if memory.key and "memory_id" not in context:
        context["memory_id"] = previous["memory_id"]
    result["context"] = context
    result["effective_scope"] = {
        k: v
        for k, v in plan.context.items()
        if k
        in (
            "line_id",
            "time",
            "product",
            "head",
            "valid_start",
            "valid_end",
            "start_time",
            "end_time",
            "cell_id",
        )
        and v is not None
    }
    if outcome == "answered":
        effective = result["effective_scope"]
        for item in evidence:
            data = item["data"]
            if item["tool"] in PREDICTIONS:
                effective["time"] = data["frame_time"]
                if item["tool"] == "rank_risk_lines":
                    effective.pop("line_id", None)
                    if plan.targets:
                        effective["line_ids"] = list(plan.targets)
            elif item["tool"] == "query_lightning":
                if plan.context.get("observation_windows") or plan.action in ("composite_report", "composite_risk"):
                    effective.setdefault("observation_windows", []).append(
                        {k: data[k] for k in ("line_id", "start_time", "end_time")}
                    )
                else:
                    effective.update(start_time=data["start_time"], end_time=data["end_time"])
