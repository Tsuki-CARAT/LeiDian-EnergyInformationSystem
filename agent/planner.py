"""Offline slot collection, task decomposition and evidence-based replies."""

import re
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from langchain_core.messages import AIMessage

from agent.data_provider import (
    MAX_CELL_ID,
    STEP,
    DataError,
    InvalidEndOfDay,
    ToolInputError,
    align,
    data_source,
    observations,
    parse_time,
    usage_note,
)
from agent.durations import DURATION, duration_label, number, observation_span
from agent.forecast import HEAD, HEAD_COUNTS, HORIZON, PRODUCT, forecast_args, selection
from agent.observation_edits import is_revision, revise_windows
from agent.observation_requests import (
    CELL_VALUE,
    CLOCK,
    CORRIDOR,
    DAY_ONLY,
    LINE,
    REL_DAY,
    SHORT_DATE,
    TIME,
    calendar_question,
    complete_interval,
    extract_windows,
    normalize_question,
    normalize_ranges,
    parse_times,
    requested_end_day,
    resolve_clock,
    resolve_windows,
)

AGGREGATE = re.compile(r"总次数|总数|总量|频次|频率|一共多少次|合计多少次")
CELL = re.compile(
    r"(?P<label>格点|网格|cell_id)\s*(?P<number>的?\s*(?:编号|ID))?\s*"
    r"(?P<assign>[是为]?\s*[=:：#]|[是为])?\s*",
    re.I,
)
NUMERAL = r"[\d零〇一二三四五六七八九十百千万]+"
TOWER = re.compile(
    r"单(?:个|座|基)?杆?塔|塔级|定位.{0,4}杆塔|杆塔定位|哪一?[基个座根些号]?\s*杆?塔"
    rf"|第\s*{NUMERAL}\s*[基个座根号]?\s*杆?塔|{NUMERAL}\s*[号#]\s*杆?塔"
    rf"|杆?塔\s*(?:的?\s*编号|号|ID|[：:#]|{NUMERAL})"
    r"|杆塔.{0,6}(?:落雷|雷击|风险最高|风险排[名行])|风险最高的?杆塔",
    re.I,
)
ENERGIZED = re.compile(r"带电|不停电|未停电|不断电|通电状态|有电状态")
FIELD_WORK = re.compile(r"作业|操作|检修|施工|维修|抢修|维护|巡检|消缺|更换|登杆|登塔")
OPTIONAL_GRID = re.compile(
    r"(?:按需|视情况|必要时)(?:再)?(?:补查|补充|查询)(?:该线路)?(?:走廊|格点|走廊格点)?概率"
)
OUTSIDE = re.compile(
    r"跳\s*闸|逐小?时|每小时|按小时"
    r"|未来\s*(?!(?:1|3|一|三)\s*(?:小时|h))[\d一二三四五六七八九十]|第\s*\d+\s*(?:小时|h)|24\s*(?:小时|h).{0,8}(?:预报|预测|巡检)",
    re.I,
)


@dataclass
class Plan:
    context: dict
    steps: list
    prompt: str = ""
    refuse: str = ""
    optional_step: tuple[str, dict] | None = None
    action: str = ""
    targets: tuple[str, ...] = ()
    expected_field: tuple | None = None
    missing: tuple[str, ...] = ()
    prompt_reason: str = ""


def offered_step(state):
    """Offer an additional action only after all mandatory evidence was verified."""
    if state["remaining"] or state["problem"] or not state["evidence"]:
        return None
    return state["plan"].optional_step


def parse_cell(query: str) -> int | str | None:
    """Keep malformed IDs intact for strict tool validation. Only omission means no ID."""
    text = TIME.sub("，", LINE.sub("，", query))
    cell = None
    for label in CELL.finditer(text):
        match = CELL_VALUE.match(text, label.end())
        if match:
            token = match[0]
            if not re.fullmatch(r"-?\d+", token):
                return token
            if cell is not None and cell != int(token):
                raise ToolInputError("单格点查询一次只能指定一个格点编号。")
            cell = int(token)
        elif label["number"] or label["assign"] or label["label"].lower() == "cell_id":
            # An explicit but unreadable ID must still fail strict validation.
            return ""
    return cell


def parse_line(query: str) -> str | None:
    """Only accept complete line IDs, even when a valid prefix exists in the data."""
    lines = LINE.findall(query)
    if re.search(r"FDR|MOCK[-_ ]?LINE", LINE.sub(" ", query), re.I):
        if data_source() == "local":
            raise ToolInputError("线路编号格式有误，请核对台账并输入完整编号。")
        raise ToolInputError("线路编号格式有误，请提供完整编号，例如 MOCK-LINE-001。")
    identifiers = {line.upper() for line in lines}
    if len(identifiers) > 1:
        raise MultipleLines("请指定一条要查询的线路。")
    if not identifiers and "线路编号" in query:
        raise ToolInputError("无法识别线路编号，请提供台账中的完整编号。")
    return next(iter(identifiers), None)


class MultipleLines(ToolInputError):
    """Only comparative turns can resolve several valid line IDs together."""


def plan_lightning(q, previous, context, dates, line, live, line_error, span):
    """Keep scope only while collecting slots. Completed turns retain the actual window."""
    when = context["time"]
    pending = previous.get("pending_scope") if previous.get("intent") == "lightning" else None
    area = "全域" in q
    corridor = bool(line or line_error or CORRIDOR.search(q))
    if area:
        scope = "both" if corridor else "area"
    elif pending == "both" and not (corridor and re.search(r"只查|仅查|改查|只看", q)):
        scope = "both"
    elif corridor or pending == "line" or context["line_id"]:
        scope = "line"
    else:
        scope = "area"

    # A fresh, unnamed corridor is not permission to guess the last line.
    refers_back = re.search(r"(?:该|这条|上一条|同一条)(?:线路|走廊|馈线)", q)
    selected = live and previous.get("selected_line")
    if (
        line_error
        or scope == "area"
        or (corridor and not line and not refers_back and not selected)
    ):
        context["line_id"] = None

    end = dates[1] if len(dates) == 2 else None
    if not span and not end and pending and not previous.get("end_time"):
        span = previous.get("observation_minutes")
        if not span and previous.get("pending_previous_hour"):
            span = -60
    # A stated cutoff is the right boundary. Its missing start cannot be
    # filled by treating the cutoff as a new starting time.
    cutoff = (
        not end
        and when
        and (
            (
                dates
                and (
                    re.search(
                        r"(?:截至|截止到?|到|至|结束时间[是为]?)\s*$", q.split(dates[0], 1)[0]
                    )
                    or re.match(r"\s*(?:之前|以前|为止|结束|截止|前的)", q.split(dates[0], 1)[-1])
                )
            )
            or (
                pending
                and previous.get("end_time")
                and not previous.get("start_time")
                and not dates
            )
        )
    )
    if cutoff and not span:
        try:
            right = parse_time(when)
        except ToolInputError:
            return Plan({}, [], "截止时间无效，请核对日期和时分。")
        context.update(pending_scope=scope, end_time=when)
        if scope != "area" and not context.get("line_id"):
            return Plan(context, [], "请补充走廊线路编号。")
        return Plan(
            context,
            [],
            f"统计截至 {right:%Y-%m-%d %H:%M}，要往前查多久或从几点开始？",
            prompt_reason="cutoff",
        )
    if cutoff:
        span = -abs(span)
    prior = previous.get("intent")
    reuse = not dates and not live and prior in ("joint", "lightning")
    same_start = end and previous.get("start_time") == when
    if (reuse or same_start) and not area and not corridor and previous.get("both_scopes"):
        scope = "both"
    try:
        if end and span and parse_time(end) - parse_time(when) != timedelta(minutes=abs(span)):
            return Plan({}, [], "起止时间和所写时长不一致，请确认实况查询范围。")
        if not end and when and span:
            if (
                reuse
                and span > 0
                and previous.get("observation_minutes", 0) < 0
                and not re.search(r"起|开始|之后|往后", q)
            ):
                span = -span
            anchor = parse_time(when)
            if span < 0:
                if reuse and prior == "joint":
                    anchor = align(anchor)
                when, end = (anchor + timedelta(minutes=span)).isoformat(), anchor.isoformat()
            else:
                end = (anchor + timedelta(minutes=span)).isoformat()
            context["observation_minutes"] = span
        elif live and not dates:
            end = (align(parse_time(when)) + STEP).isoformat()
        elif reuse:
            end = previous.get("end_time")
            start = previous.get("start_time")
            minutes = previous.get("observation_minutes")
            if minutes:
                context["observation_minutes"] = minutes
            if prior == "joint" or (start and parse_time(start) != parse_time(when)):
                anchor = parse_time(when)
                if prior == "joint" or previous.get("head") and end == align(anchor).isoformat():
                    anchor = align(anchor)
                if (
                    not minutes
                    or minutes >= 0
                    or parse_time(end) != anchor
                    or parse_time(start) != anchor + timedelta(minutes=minutes)
                ):
                    return Plan({}, [], "上次实况时段与起报时刻不一致，请补充完整起止时间。")
                when = start
            if when and not end and not pending:
                return Plan({}, [], "上次落雷查询的结束时间不明确，请补充完整起止时间。")
    except (ToolInputError, OverflowError):
        return Plan({}, [], "请提供有效的实况起止时间。")

    if (scope != "area" and not context["line_id"]) or not when:
        context.update(pending_scope=scope, start_time=when, end_time=end)
        if span:
            context["observation_minutes"] = span
        if scope != "area" and not context["line_id"]:
            return Plan(context, [], line_error or "请选择要查询的线路，或输入完整线路编号。")
        if span and span < 0:
            return Plan(
                context,
                [],
                f"请补充往前查询{duration_label(-span)}的截止时刻，例如 2026-06-15 12:45。",
            )
        return Plan(context, [], "请补充落雷查询的起始时间，例如 2026-06-15 11:45。")
    if not end:
        try:
            anchor = parse_time(when)
        except ToolInputError:
            return Plan(context, [], "开始时间无效，请核对日期和时分。", missing=("time",))
        context.update(pending_scope=scope, start_time=when)
        label = ("全域和" if scope == "both" else "") + (
            context["line_id"] + " 走廊" if scope != "area" else "全域"
        )
        return Plan(
            context,
            [],
            f"{label}从 {anchor:%Y-%m-%d %H:%M} 开始，要统计多久或到几点结束？",
            prompt_reason="duration",
        )
    if pending and bool(previous.get("start_time")) != bool(previous.get("end_time")):
        direction = "duration" if previous.get("start_time") else "cutoff"
        try:
            interval = parse_time(end) - parse_time(when)
            if interval <= timedelta():
                return Plan(
                    previous.copy(),
                    [],
                    "结束时刻须晚于开始时刻。跨日请标明次日或完整日期。",
                    prompt_reason=direction,
                )
        except ToolInputError as exc:
            return Plan(previous.copy(), [], str(exc), prompt_reason=direction)
    if scope == "both":
        context["both_scopes"] = True

    context.update(start_time=when, end_time=end)
    args = {"start_time": when, "end_time": end}
    # Only a pair of explicit identical endpoints represents the empty set.
    # Keep strict validation for incomplete intervals and external callers.
    if len(dates) == 2 and dates[0] == dates[1] and data_source() == "local":
        args["allow_empty"] = True
    steps = []
    if scope in ("area", "both"):
        steps.append(("query_lightning", dict(args, line_id=None)))
    if scope in ("line", "both"):
        steps.append(("query_lightning", dict(args, line_id=context["line_id"])))
    return Plan(context, steps)


def window_plan(rows, *, explain=False):
    context = {"intent": "lightning", "observation_windows": rows}
    lines = {r["line_id"] for r in rows if r.get("line_id")}
    if len(lines) == 1:
        context["line_id"] = next(iter(lines))
    if len({r.get("time") for r in rows}) == 1:
        context["time"] = rows[0].get("time")
    for row in rows:
        if row.get("time") and not (row.get("minutes") or row.get("end_time")):
            row["calendar_day"] = row["time"][:10]
    if any(r.get("calendar_day") for r in rows):
        prompt = calendar_question(rows, explain=explain)
        return Plan(
            context,
            [],
            (prompt["detail"] + "。" if prompt["detail"] else "") + prompt["question"],
            prompt_reason="calendar_scope",
            action="explain_time" if explain else "",
        )
    missing_line = any(r.get("needs_line") for r in rows)
    missing_time = any(not r.get("time") for r in rows)
    if missing_line or missing_time:
        if missing_line:
            context["pending_scope"] = "both"
        if not missing_time and not context.get("time"):
            context["time"] = rows[0].get("time")
        if missing_time:
            spans = [r["minutes"] for r in rows if r.get("minutes")]
            if spans:
                context["observation_minutes"] = max(spans, key=abs)
        fields = "和".join(
            name
            for name, needed in [("走廊线路编号", missing_line), ("共同的查询时刻", missing_time)]
            if needed
        )
        return Plan(context, [], f"已保留各范围的查询条件，请补充{fields}。")
    steps = resolve_windows(rows)
    return Plan(context, steps)


def requests_current(query: str) -> bool:
    return any(
        word in query
        for word in (
            "当前",
            "现在",
            "实时",
            "本帧",
            "这一帧",
            "此帧",
            "这帧",
            "此刻",
            "目前这帧",
            "预测大屏",
            "回放进度",
        )
    )


FORECAST_INTENTS = {"line", "grid", "joint", "rank", "report", "adaptive_line"}
RANK_REQUEST = re.compile(
    r"排行|排名|哪(?:些|几条)(?:线路|馈线)|重点值守|重点线路|值守线路|"
    r"哪条(?:线路|馈线).{0,8}风险最高|风险最高.{0,6}哪条(?:线路|馈线)"
)
NEW_TIME = re.compile(r"(?:不(?:要|想|再)?|别|无需)(?:再)?(?:沿用|用上次|用之前|按上次|按原)")
TIME_REFERENCE = re.compile(
    r"沿用|照旧|不变|同(?:一|样|个|时段|期)|相同|上次|刚才|刚刚|上面|上述|前面|上一|"
    r"之前的|该时|这(?:个|一)?时段|这一轮|本次起报|原(?:来|先|时|起报)|接着|继续"
)
ISSUE_EDIT = re.compile(
    rf"(?:那|请|帮我|我想要|我想|我要|我说|希望|需要|应该|其实|就|的是|是|要|的|以|按|用|"
    rf"从|在|为|时间|时刻|起报|开始|预测|改为|换到|改成|再看|看看|看|查|换成|改到|再查|"
    rf"调整为|改|到|设为|[，,：:\s])*+"
    rf"(?P<stamp>(?:{REL_DAY}|{SHORT_DATE})?\s*{CLOCK})"
    r"(?:开始|算起|起报|起|预测|的|呢|吧|怎么样|[?？。，,\s])*"
)


def issue_reply(q, previous):
    """Expand a time-only reply, never a fresh request, range or observation cutoff."""
    if previous.get("intent") not in FORECAST_INTENTS:
        return q
    candidate = previous.get("suggested_time")
    anchor = previous.get("time") or candidate
    if previous.get("issue_day"):
        anchor = previous["issue_day"] + " 00:00"
    if not anchor:
        return q
    if re.fullmatch(rf"(?:改到|换到|改成|从)?(?:{SHORT_DATE}|{REL_DAY})[。？?]?", q):
        day = re.search(rf"{SHORT_DATE}|{REL_DAY}", q)[0]
        return resolve_clock(day + " 00:00", anchor)[:10]
    if (
        candidate
        and re.fullmatch(
            r"(?:就|还|是|请|按|用|选|沿用|继续|上次|之前|刚才|上一轮|原来|那个|的|起报|时间|时刻|不变|照旧|[。！\s])+",
            q,
        )
        and TIME_REFERENCE.search(q)
        and re.search("沿用|照旧|不变|就用|还是|用上次", q)
    ):
        return candidate
    if match := ISSUE_EDIT.fullmatch(q):
        return resolve_clock(match["stamp"].strip(), anchor)
    return q


def independent_task(q, previous):
    """A named business question needs its own slots, even without a leading verb."""
    if not previous or requests_current(q) or TIME_REFERENCE.search(q):
        return False
    if re.search(r"^(?:改|换|再看|那(?:就)?(?:换|改))|该线路|这条|那条|该走廊|它的|已确认", q):
        return False
    # Converting a completed joint analysis to a report has no new query slots.
    if previous.get("intent") == "joint" and re.fullmatch(
        r"(?:请|帮我)?生成(?:雷电)?(?:预警)?报告[。！]?", q
    ):
        return False
    if previous.get("observation_windows") and q == "重新查询实况落雷":
        return False
    if previous.get("intent") == "report" and re.search("改|换|调整|重新生成", q):
        return False
    if re.search(r"重新查询|另查|换个问题|重新统计", q):
        return True
    if re.search("为什么|为何|解释|对比一下|比较一下|汇总刚才", q):
        return False
    if RANK_REQUEST.search(q) and not re.search("排名第|排行第|报告", q):
        return True
    # Short replies may complete a pending selection, or switch just one line.
    if previous.get("intent") in {"line", "joint", "rank"} and re.fullmatch(
        r"(?:那|再)?\s*FDR-[A-Z0-9_-]+\s*(?:风险)?(?:呢)?[？?。]?", TIME.sub("", q).strip(), re.I
    ):
        return False
    if re.search(r"未来|短临|预报|双头|预测头|[13]h[_×]", q, re.I) and re.search(
        r"风险|概率|联合研判|预警|报告|校验|暴露|值守|预测次数|预测强度", q
    ):
        return True
    if re.search(r"预警报告|生成.*报告|联合研判|预测校验|同窗校验|同窗对照", q):
        return True
    if re.search(r"(?:全域|全网|格点|网格|走廊).*概率|格点\s*\d+.*预测", q):
        return True
    if re.search(r"风险|暴露杆塔", q) and (LINE.search(q) or "线路" in q or "馈线" in q):
        return True
    # An explicit line plus a standalone measure request starts a new task.
    # Otherwise a previous forecast frame can silently supply its time/product.
    if LINE.search(q) and re.search(r"措施|防雷建议|防雷措施|规程", q):
        return True
    if q.startswith("那"):
        return False
    if (
        previous.get("pending_scope")
        or previous.get("observation_windows")
        and any(r.get("calendar_day") for r in previous["observation_windows"])
    ):
        return False
    return bool(
        re.search(r"历史落雷|实况落雷|全域落雷|落雷明细|查.*落雷|统计.*落雷|走廊落雷|落雷频次", q)
        and not re.search("前一|过去|单独|只看|只查|起报前|那.*呢|往前|回看|改成", q)
    )


def starts_request(q, previous):
    """Distinguish a new, scoped question from a change to an existing query."""
    if data_source() == "local":
        if previous and not requests_current(q) and NEW_TIME.search(q):
            return True
        if TIME_REFERENCE.search(q):
            return False
        if independent_task(q, previous):
            return True
    if (
        not previous
        or requests_current(q)
        or re.search(
            r"^(?:那|再|改|换|还)|刚才|之前的|上一|同一|同样|沿用|相同|该线路|这条|上述|上面|呢|继续|已确认",
            q,
        )
    ):
        return False
    scope = LINE.search(q) or "全域" in q
    if re.search(
        r"^(?:请|麻烦|帮我|我想|想)*(?:查询|查一下|查查|统计|查看|研判|预测|分析|查|生成)", q
    ):
        return bool(
            re.search("实况|落雷|风险|概率|预警|排行|排名|预测|雷击|联合|报告", q)
            and (scope or TIME.search(q) or DAY_ONLY.search(q))
        )
    if (
        previous.get("intent") == "lightning"
        and TIME.search(q)
        and LINE.search(q)
        and re.search("风险|联合研判|报告", q)
    ):
        return True
    return bool(
        scope
        and re.search("走廊落雷|实况落雷", q)
        and not re.search("过去|前|实况和|结合|只看|单独|联合|同期|同时段", q)
    )


def asks_about_time(q, previous):
    """A question about a pending time field is not a new query."""
    return bool(
        previous
        and re.search(
            r"哪[个一条项段里]|不充分|不完整|不清楚|没说清|还缺|缺少|什么意思|还要补|要补充|还是.*[?？]",
            q,
        )
        and re.search(
            "时间|日期|时刻|几点|哪一段|时段|开始|截止|结束|不充分|不完整|还缺|要补充|什么意思", q
        )
        and not re.search("重新查询|另外查|换个问题", q)
        and not TIME.search(q)
        and not DURATION.search(q)
    )


def explain_pending_time(previous):
    rows = previous.get("observation_windows") or []
    if any(r.get("calendar_day") for r in rows):
        return window_plan([dict(r) for r in rows], explain=True)
    if previous.get("pending_lookback"):
        return Plan(
            previous.copy(),
            [],
            "起报时间已确定。还需要确认起报前回看多久的实况落雷。",
            prompt_reason="lookback",
        )
    if (
        previous.get("intent") in FORECAST_INTENTS
        and not previous.get("time")
        and previous.get("issue_clock")
    ):
        return Plan(
            previous.copy(),
            [],
            f"请确认 {previous['issue_clock']} 是哪一天的起报时刻？",
            missing=("time",),
            prompt_reason="batch_date",
        )
    if previous.get("suggested_time") and not previous.get("time"):
        return Plan(
            previous.copy(),
            [],
            "还缺本次预测的起报时间。上次的起报时间只是候选，需要你确认。",
            missing=("time",),
        )
    if previous.get("issue_day") and not previous.get("time"):
        return Plan(
            previous.copy(),
            [],
            f"起报日期是 {previous['issue_day']}，还缺当天的起报时刻。",
            missing=("time",),
        )
    if previous.get("intent") != "lightning" or not previous.get("pending_scope"):
        return None
    subject = (previous.get("line_id") or "线路") + " 走廊"
    if previous["pending_scope"] == "area":
        subject = "全域"
    elif previous["pending_scope"] == "both":
        subject = "全域和" + subject
    left, right = previous.get("start_time"), previous.get("end_time")
    if left and not right:
        day = previous.get("end_day", "")
        return Plan(
            previous.copy(),
            [],
            f"{subject}已确定从 {parse_time(left):%Y-%m-%d %H:%M} 开始。还缺截止时刻，要统计到{day}几点？",
            prompt_reason="duration",
        )
    if right and not left:
        return Plan(
            previous.copy(),
            [],
            f"{subject}已确定统计到 {parse_time(right):%Y-%m-%d %H:%M}，还缺开始时刻。要从何时开始？",
            prompt_reason="cutoff",
        )
    if not left and not right:
        return Plan(
            previous.copy(),
            [],
            f"{subject}的统计时段还没确定，请提供日期和时刻。",
            missing=("time",),
        )
    return None


DETAIL = re.compile(
    r"明细|(?:落雷|雷击|正闪|负闪).{0,18}前\s*[\d零一二两三四五六七八九十百]+\s*(?:条|次|笔)(?!线路)|前\s*[\d零一二两三四五六七八九十百]+\s*(?:条|次|笔)(?:正闪|负闪|落雷|雷击)|逐[条点笔次]|落雷点(?:列表|记录|详情|有哪些|在哪|分布|[？?。]?$)|每(?:个|条|次|笔)(?:实际)?落雷|每一(?:个|条|次|笔)落雷|回击记录|落雷记录|(?:最新|最强|最近|最早).{0,6}(?:条|次|笔)(?:正闪|负闪|落雷|雷击)"
)
HOT_CELLS = re.compile(
    r"(?:落雷|雷击|正闪|负闪|热点|活跃).{0,24}(?:格点|网格|格子)|(?:格点|网格|格子).{0,16}(?:落雷|雷击|热点)"
)
COUNT_TOKEN = r"[\d零一二两三四五六七八九十百]+"


def detail_plan(plan, query, previous):
    """Keep paging anchored to the user's verified interval even as replay advances."""
    if plan.refuse:
        return plan
    page_request = re.fullmatch(
        r"(?:请|继续|再看|翻到|查看|明细|\s)*(上|下|第\s*" + COUNT_TOKEN + r")\s*一?页[。？！?]?",
        query,
    )
    change_sign = previous.get("detail_order") and re.fullmatch(
        r"(?:只看|只查|换成|改成|那|看)?(正闪|负闪|全部)(?:的)?(?:明细)?呢?[？?。]?", query
    )
    show_all = previous.get("detail_order") and re.fullmatch(
        r"(?:请|再|查看|显示|列出|展开|看)*(?:所有|全部)(?:的)?(?:落雷|逐点)?(?:记录|明细)[？?。]?",
        query,
    )
    if page_request or change_sign or show_all:
        if (
            previous.get("intent") != "lightning"
            or not previous.get("detail_order")
            or not previous.get("start_time")
            or not previous.get("end_time")
        ):
            return Plan({}, [], "请先查询一个时段的逐点明细，例如“当前帧落雷明细”。")
        action = page_request[1] if page_request else "第1"
        try:
            page = (
                previous.get("detail_page", 1) + (1 if action == "下" else -1)
                if action in ("上", "下")
                else number(action[1:].strip())
            )
        except ValueError:
            page = 0
        if not 1 <= page <= 100000:
            return Plan(previous.copy(), [], "页码从第 1 页开始，请核对要查看的页码。")
        ctx = dict(previous, detail_page=page)
        if show_all:
            ctx.update(detail_limited=False, detail_size=10)
        elif change_sign:
            ctx["detail_sign"] = change_sign[1] if change_sign[1] != "全部" else None
        args = {
            k: ctx[k]
            for k in (
                "start_time",
                "end_time",
                "line_id",
                "detail_order",
                "detail_size",
                "detail_page",
                "detail_sign",
            )
            if k in ctx
        }
        # A typed page request explicitly extends the previous selection.
        args["detail_limited"] = bool(ctx.get("detail_limited")) and page == 1
        return Plan(ctx, [("query_lightning", args)], action="lightning_details")
    if not DETAIL.search(query) or plan.context.get("intent") != "lightning":
        return plan
    if plan.prompt:
        return plan
    if len(plan.steps) != 1 or plan.steps[0][0] != "query_lightning":
        return Plan({}, [], "逐点明细一次展示一个统计范围，请选择全域或一条线路走廊。")
    sizes = re.findall(
        r"(" + COUNT_TOKEN + r")\s*(?:条|次|笔|名|个(?=(?:正闪|负闪)?落雷点))", query
    )
    sizes += re.findall(
        r"(?:前|top)\s*(" + COUNT_TOKEN + r")(?=\s*(?:[，。！？,!?]|$))", query, re.I
    )
    pages = re.findall(r"第\s*(" + COUNT_TOKEN + r")\s*页", query)
    limited = bool(sizes) and not pages and not re.search(r"每\s*页|一页|每一页", query)
    try:
        page = number(pages[0]) if pages else 1
        if len(pages) > 1 or not 1 <= page <= 100000:
            raise ValueError
    except ValueError:
        return Plan({}, [], "请指定一个有效的明细页码，从第 1 页开始。")
    try:
        counts = {number(s) for s in sizes}
        size = next(iter(counts), 10)
        if len(counts) > 1 or not 1 <= size <= 20:
            raise ValueError
    except ValueError:
        if limited:
            return Plan({}, [], "请指定要列出的明细条数（1 至 20 条），也可以选择查看全部明细。")
        return Plan({}, [], "明细每页可显示 1 至 20 条，请指定每页条数。")
    sign = next((s for s in ("正闪", "负闪") if s in query), None)
    if "正闪" in query and "负闪" in query:
        sign = None
    order = (
        "peak"
        if re.search("最强|强度|绝对值|峰值|最大|电流降序|由强到弱", query)
        else "latest"
        if re.search("最新|最近|从晚到早|倒序", query)
        else "time"
    )
    opts = dict(
        detail_order=order,
        detail_size=size,
        detail_page=page,
        detail_sign=sign,
        detail_limited=limited,
    )
    plan.context.update(opts)
    plan.steps[0][1].update(opts)
    plan.action = "lightning_details"
    return plan


def make_plan(
    query: str, previous: dict, current_frame: str | None = None, *, continuation=False
) -> Plan:
    """Collect explicit slots, ask before guessing, and plan only supported actions."""
    q = normalize_question(query.strip())
    original = q
    # Count phrases in a hotspot question are list limits, never cell IDs.
    observation = not re.search(r"预测|预报|概率|风险|预警|报告|校验|未来|措施|研判", q)
    if observation and HOT_CELLS.search(q):
        q = re.sub(
            r"(?:最多|最密集|最高|最频繁|最活跃|最集中)的?\s*("
            + COUNT_TOKEN
            + r")\s*个?\s*(?=格点|网格|格子)",
            r"前\1个",
            q,
        )
        q = re.sub(r"((?:格点|网格|格子))\s*(?:是|为)(?=哪|什么|几|多少|谁)", r"\1", q)
        q = re.sub(r"(格点|网格|格子|热点|落雷次数)(?:的)?(?:排行(?:榜)?|排名)", r"\1", q)
        q = re.sub(r"(?:排名|排行)前", "前", q)
        q = re.sub(r"前\s*(" + COUNT_TOKEN + r")\s*的(?=格点|网格|格子)", r"前\1个", q)
        if re.search(
            r"(?:哪一?个|哪个).{0,9}(?:格点|网格|格子)|(?:格点|网格|格子)哪一?个", q
        ) and not re.search(r"前\s*" + COUNT_TOKEN, q):
            q += " 前1个"
        if "实况" not in q:
            q += " 实况"
    if (
        observation
        and DETAIL.search(q)
        and "落雷" not in q
        and (requests_current(q) or previous.get("intent") == "lightning")
    ):
        q += " 落雷"
    if (
        requests_current(q)
        and observation
        and re.search(r"实况|落雷|雷击|热点|正闪|负闪|电流|明细|活跃格|雷电数据", q)
    ):
        # A newly requested live observation must not inherit a prior history window or an unrelated line.
        if not re.search("该线路|这条|同一|上面|刚才|它的|那条|该走廊", q) and not previous.get(
            "selected_line"
        ):
            previous = {}
    # A question about the stated endpoint is not a third timestamp.
    boundary = re.search(
        r"[，,。；;]\s*(?:请|再)?(?:检查|核对|说明|确认|看看)?\s*(\d{1,2}:\d{2})\s*(?:是否|会不会|算不算|算|会|有没有)?(?:计入|包含|算在内|包括)(?:吗|了)?[？?。]?$",
        q,
    )
    if boundary:
        prefix = q[: boundary.start()]
        clocks = re.findall(r"(?<![\d:])\d{1,2}:\d{2}(?![:\d])", prefix)
        if len(clocks) == 2 and boundary[1] in clocks:
            q = prefix
    # Store both clocks when only the civil date is missing.
    short_range = re.search(
        r"(?<![\d:])(\d{1,2}:\d\d)\s*(?:到|至|–|—|~|～|-)\s*(\d{1,2}:\d\d)(?![:\d])", q
    )
    if (
        short_range
        and data_source() == "local"
        and not TIME.search(q)
        and not DAY_ONLY.search(q)
        and not previous.get("pending_scope")
        and not previous.get("observation_windows")
        and not re.search("报告|风险|预测|概率|当前|未来|带电|单塔|未注册|本地文件|跳闸", q)
        and not re.search(r"\d{4}[-/年]|次日|第二天|当天|月|号|昨天|今天", q)
        and len(re.findall(r"\d{1,2}:\d\d", q)) == 2
    ):
        first, last = [c.zfill(5) for c in short_range.groups()]
        try:
            line = parse_line(q)
        except ToolInputError as e:
            return Plan({}, [], str(e))
        if not CORRIDOR.search(q) or line:
            ctx = dict(
                intent="lightning",
                issue_clock=first,
                clock_end=last,
                line_id=line,
                both_scopes=bool(line and "全域" in q),
            )
            subject = ("全域和" if ctx["both_scopes"] else "") + (
                line + " 走廊" if line else "全域"
            )
            return Plan(
                ctx,
                [],
                f"{subject} {first} 至 {last} 要查哪一天？只需补充日期，例如 2026-06-15。",
                prompt_reason="clock_date",
            )
    # Resolve a clock edit against an established forecast, never the machine date.
    try:
        q = issue_reply(q, previous)
    except ToolInputError as exc:
        return Plan(previous.copy(), [], str(exc), missing=("time",), prompt_reason="bad_time")
    if (
        not continuation
        and not asks_about_time(original, previous)
        and not is_revision(original, previous)
        and starts_request(original, previous)
    ):
        previous = {}
    report_edit = previous.get("intent") == "report" and re.search(r"改|换|重[新做]|调整", q)
    if (
        report_edit
        and re.search(r"top\s*\d+|前\s*[一二三四五六七八九十两\d]+\s*(?:条|名|位)", q, re.I)
        and not re.search("实况|历史|格点|落雷次数", q)
    ):
        q = re.sub(
            r"(?:top|前)\s*[一二三四五六七八九十两\d]+\s*(?:条|名|位)?\s*(?=改|换|调整)",
            "",
            q,
            flags=re.I,
        )
        q += " 预警报告"
    if "报告" in q:
        q = re.sub(r"重点线路|线路排行|线路排名", "重点清单", q)
    if (
        data_source() == "local"
        and not TIME.search(q)
        and not DAY_ONLY.search(q)
        and not previous.get("time")
        and not previous.get("issue_day")
        and (
            re.search("风险|概率|值守|报告|排行|排名|研判|哪些线路", q)
            or previous.get("intent") in FORECAST_INTENTS
        )
    ):
        clocks = re.findall(r"(?<![\d:])\d{1,2}:\d{2}(?![\d:])", q)
        if len(clocks) == 1:
            if previous.get("intent") in FORECAST_INTENTS and ISSUE_EDIT.fullmatch(q):
                clock = clocks[0].zfill(5)
                return Plan(
                    dict(previous, issue_clock=clock),
                    [],
                    f"请确认 {clock} 是哪一天的起报时刻？",
                    prompt_reason="batch_date",
                )
            draft = _plan(q.replace(clocks[0], " "), previous, current_frame)
            if draft.prompt and draft.context.get("intent") in (
                "grid",
                "line",
                "rank",
                "report",
                "joint",
            ):
                draft.context["issue_clock"] = clocks[0]
                draft.prompt = f"请确认 {clocks[0]} 是哪一天的起报时刻？"
                draft.prompt_reason = "batch_date"
                return draft
    plan = _plan(q, previous, current_frame)
    if data_source() == "local":
        plan = detail_plan(plan, original, previous)
        if plan.action == "lightning_details":
            return plan
    if plan.refuse or plan.context.get("intent") not in (
        "rank",
        "lightning",
        "grid",
        "measures",
        "report",
    ):
        return plan
    if (
        plan.context["intent"] == "lightning"
        and observation
        and ("正闪" in q) != ("负闪" in q)
        and (HOT_CELLS.search(q) or re.search("热点|仅统计|只看|只查", q))
        and data_source() == "local"
    ):
        for tool, args in plan.steps:
            if tool == "query_lightning":
                args["only_sign"] = "正闪" if "正闪" in q else "负闪"
    # A display limit must not replace a requested size, including on follow-ups.
    limits = re.findall(
        r"(?:前|top)\s*([零一二两三四五六七八九十百\d]+)\s*(?=名|个(?!小时)|条|座|格|项|位|处|重[新做]|预警报告|[，。？,?]|$)",
        q,
        re.I,
    )
    try:
        amounts = {number(n) for n in limits}
        if len(amounts) > 1:
            raise ValueError
        count = next(
            iter(amounts),
            previous.get("result_limit")
            if previous.get("intent") == plan.context["intent"]
            else None,
        )
        if count is not None and not 1 <= count <= 20:
            raise ValueError
    except ValueError:
        return Plan({}, [], "请明确要列出的数量，每次可列出 1 至 20 项。")
    if count:
        plan.context["result_limit"] = count
        for tool, args in plan.steps:
            if tool in (
                "query_lightning",
                "rank_risk_lines",
                "query_grid_probability",
                "build_report",
            ):
                args["top_n"] = count
            elif tool == "search_measures":
                args["top_k"] = count
    return plan


def _plan(q, previous, current_frame):
    # Translate the dashboard's Chinese window labels before normal slot validation.
    q = re.sub(r"短临预测\s*未来\s*([13一三])\s*个?小时", r"双头未来\1小时", q)
    q = re.sub(r"未来\s*([13一三])\s*个小时", r"未来\1小时", q)
    q = re.sub(r"逐小时预测\s*第(\d+)小时", r"1h_24 第\1头", q)

    def segment(match):
        start, end = map(int, match.groups())
        if end == start + 3 and start % 3 == 0:
            return f"3h_8 第{end // 3}头"
        return match[0]

    q = re.sub(r"三小时分段预测\s*未来(\d+)[–-](\d+)小时", segment, q)
    local = data_source() == "local"
    pending = previous.get("pending_scope")
    left, right = previous.get("start_time"), previous.get("end_time")
    try:
        q = normalize_ranges(q)
        if previous.get("intent") == "lightning":
            if left and pending:
                if pending and not right and (day := requested_end_day(q, left)):
                    subject = previous.get("line_id") or "全域"
                    if pending == "both":
                        subject = "全域和" + subject
                    return Plan(
                        dict(previous, end_day=day),
                        [],
                        f"{subject}从 {parse_time(left):%Y-%m-%d %H:%M} 开始，到 {day} 几点结束？",
                        prompt_reason="duration",
                    )
                q = normalize_ranges(
                    complete_interval(
                        q, left, correction=bool(right), end_day=previous.get("end_day")
                    )
                )
            elif pending and right:
                q = complete_interval(q, right, reverse=True)
    except ToolInputError as exc:
        if pending and (left or right):
            retained = previous.copy()
            if isinstance(exc, InvalidEndOfDay) and left and not right:
                retained["end_day"] = exc.day
            return Plan(retained, [], str(exc), prompt_reason="duration" if left else "cutoff")
        return Plan({}, [], str(exc))
    # The work may precede the operating condition, or be separated by modifiers.
    compact = re.sub(r"\s+", "", q)
    if ENERGIZED.search(compact) and FIELD_WORK.search(compact):
        return Plan(
            {},
            [("get_data_capabilities", {})],
            refuse="已核对能力边界。无法判断带电作业或检修是否安全，不能据此安排作业。"
            "可改问“指定时段内该线路走廊的落雷次数是多少？”",
        )
    if TOWER.search(q):
        line = LINE.search(q)
        target = line[0].upper() if line else previous.get("line_id") or "该线路"
        return Plan(
            {"line_id": target},
            [("get_data_capabilities", {})],
            refuse="已核对能力边界。2 km 格点无法定位单塔，也无法判断单座杆塔的风险或排名。",
        )
    unmatched = re.search(
        r"未来\s*(?:3[.．]5\s*(?:小时|h)|三(?:点五小时|个?半小时)|3个?半小时)", q, re.I
    )
    if unmatched and not local:
        return Plan(
            {},
            [("get_data_capabilities", {})],
            refuse="已核对模拟能力。未来 3.5 小时没有对应预测头。是否改问双头产品第 2 头的累计 3 小时风险？",
        )
    if unmatched:
        # Preserve requested slots but never inherit a head for the unmatched AQ1 horizon.
        cleaned = q[: unmatched.start()] + " " + q[unmatched.end() :]
        plan = make_plan(
            cleaned,
            {k: v for k, v in previous.items() if k not in ("head", "product")},
            current_frame,
        )
        context = {
            k: v for k, v in plan.context.items() if k in ("line_id", "time", "cell_id", "intent")
        }
        return Plan(
            context,
            [],
            "未来 3.5 小时没有对应预测头，不能用 3 小时替代。请确认产品和预测头，例如双头第 2 头为累计 3 小时。",
            prompt_reason="unsupported_horizon",
        )
    # A historical window starting at a specified time is not a forecast lead.
    if re.search(r"实况|历史|实测|观测", q) and not re.search(
        r"联合|预测|风险|研判|报告|预报|概率", q
    ):
        q = re.sub(r"起(的)?\s*未来", "起", q)
    if local and re.search(r"未注册工具|读(?:取)?本地文件|打开本地文件", compact):
        return Plan(
            {},
            [("get_data_capabilities", {})],
            refuse="已核对能力边界。只能使用已注册的业务工具，不能读取任意本地文件。可查询支持的数据和能力。",
        )
    if (
        local
        and re.search(r"未来.*(?:实况|实测|实际观测)|(?:实况|实测).*未来", q)
        and not re.search("预测|预报|联合|研判|报告|风险|概率|结合|起报前|双头", q)
        and not PRODUCT.search(q)
    ):
        return Plan(
            {},
            [("get_data_capabilities", {})],
            refuse="已核对能力边界。未来尚未发生，无法提供实况落雷。可改查有观测记录的历史时段，或指定起报时间查询未来落雷概率。",
        )
    if local and re.search(r"24\s*(?:小时|h).*逐小时|逐小时.*24\s*(?:小时|h)", q, re.I):
        return Plan(
            {},
            [("get_data_capabilities", {})],
            refuse="不能一次输出全部 24 段预报。",
            action="hourly_capability",
        )
    if OUTSIDE.search(q):
        return Plan(
            {},
            [("get_data_capabilities", {})],
            refuse="已核对能力边界。当前无法提供此类判断。可改问“指定时段内全域落雷多少次？”",
        )
    if re.search(
        r"能力|数据范围|能做什么|支持什么|(?:哪些|可用|支持).{0,5}(?:产品|预测头|起报)|(?:产品|预测头|起报).{0,5}(?:可用|有哪些|范围)",
        q,
    ):
        return Plan({}, [("get_data_capabilities", {})])
    if (
        local
        and not TIME.search(q)
        and re.search("落雷|实况|历史", q)
        and len(DAY_ONLY.findall(q)) == 1
        and not re.search("预测|风险|预警|报告|研判", q)
    ):
        day = DAY_ONLY.search(q)[0]
        try:
            at = parse_time(day + " 00:00")
            src = observations()
            if not src.start <= at < src.end:
                return Plan(
                    {},
                    [("get_data_capabilities", {})],
                    refuse=f"{day} 时间越界。可用实况为北京时间 {src.start:%Y-%m-%d %H:%M} 至 {src.end:%Y-%m-%d %H:%M}（不含截止时刻）。请改查范围内的日期。",
                )
        except (ToolInputError, DataError):
            pass
    if (
        previous.get("pending_lookback")
        and previous.get("time")
        and not re.search(
            r"未来|预测|风险|报告|研判|查询|全域|走廊|FDR|MOCK|格点|当前|实时", q, re.I
        )
        and DURATION.search(q)
        and not TIME.search(q)
    ):
        # Bind a duration answer to the pending task (including “回看两小时实况”).
        try:
            minutes = observation_span(q, anchored=True)
        except ToolInputError as exc:
            return Plan(previous.copy(), [], str(exc), prompt_reason="lookback")
        if minutes:
            q = (
                "预警报告" if previous.get("intent") == "report" else "联合研判"
            ) + f" 起报前{abs(minutes)}分钟"
            if "measures" in previous.get("decision_tasks", []):
                q += " 防雷措施"
    try:
        if asks_about_time(q, previous) and (clarify := explain_pending_time(previous)):
            return clarify
        if revision := revise_windows(q, previous):
            rows, edit = revision
            if edit:
                if edit.get("index") is not None:
                    row = rows[edit["index"]]
                    label = row.get("line_id") or "全域"
                    return Plan(
                        dict(previous, observation_windows=rows, pending_edit=edit),
                        [],
                        f"{label} 原来统计了多天。截止时刻要改为哪一天的 {edit['value']}？",
                        prompt_reason="edit_day",
                    )
                field = "截止" if edit["field"] == "end" else "开始"
                return Plan(
                    dict(previous, observation_windows=rows, pending_edit=edit),
                    [],
                    f"要把哪一项的{field}时刻改为 {edit['value']}？请选择上次统计的范围。",
                    prompt_reason="edit_scope",
                )
            plan = window_plan(rows)
            if (
                not plan.prompt
                and not previous.get("observation_windows")
                and len({(r["time"], r["end_time"]) for r in rows}) == 1
            ):
                # Preserve the ordinary shared-window context for subsequent follow-ups.
                plan.context.pop("observation_windows")
                plan.context.update(start_time=rows[0]["time"], end_time=rows[0]["end_time"])
                if len(rows) > 1:
                    plan.context["both_scopes"] = True
            return plan
        if windows := extract_windows(q, previous):
            return window_plan(windows)
    except ToolInputError as exc:
        return Plan({}, [], str(exc))
    except OverflowError:
        return Plan({}, [], "查询时间越界，请核对每个范围的时间。")
    try:
        # An issue date alone is useful, but a prediction still needs an issue clock.
        issue_day = None
        if not TIME.search(q) and (
            re.search("预测|预报|风险|研判|警报|预警|报告|概率|排行|值守|未来", q)
            or previous.get("intent")
            in ("line", "joint", "grid", "rank", "report", "adaptive_line")
        ):
            days = DAY_ONLY.findall(q)
            if len(days) == 1:
                parse_time(days[0] + " 00:00")
                issue_day = days[0]
                q = DAY_ONLY.sub(" ", q)
            elif not days and not previous.get("time"):
                issue_day = previous.get("issue_day")
            if issue_day:
                q = re.sub(
                    r"(?<![\d:])\d{1,2}:\d{2}(?![\d:])",
                    lambda m: issue_day + " " + m[0].zfill(5),
                    q,
                    count=1,
                )
        dates = parse_times(PRODUCT.sub("，", q))
        window_text = LINE.sub("，", TIME.sub("，", q))
        # “结合实况，研判…起三小时风险” describes the forecast after the issue time.
        risk_window = re.search(
            DURATION.pattern + r"(?:内|的)?\s*(?:雷电|落雷)?(?:风险|预测|预警)",
            HORIZON.sub("，", window_text),
            re.I,
        )
        if risk_window and not risk_window["before"] and not HORIZON.search(window_text):
            lead = observation_span(risk_window[0], anchored=True)
            if lead not in (60, 180):
                return Plan({}, [], "该累计预测时长不受支持，请选择未来1小时或未来3小时。")
            q += f" 未来{lead // 60}小时"
            window_text = (
                window_text[: risk_window.start()] + "，" + window_text[risk_window.end() :]
            )
        span = observation_span(window_text, anchored=bool(dates or requests_current(q)))
        if (
            span
            and span > 0
            and not previous.get("pending_lookback")
            and (risk_window or not re.search("实况|历史|实测|观测|过去", q))
            and (
                re.search("预测|预报|风险|预警|概率|研判|报告", q)
                or (
                    not re.search("落雷|全域", q)
                    and previous.get("intent") in ("line", "grid", "joint", "rank", "report")
                )
            )
        ):
            if span not in (60, 180) or HORIZON.search(q):
                return Plan({}, [], "该累计预测时长不受支持，请选择未来1小时或未来3小时。")
            q += f" 未来{span // 60}小时"
            span = None
        cell = parse_cell(PRODUCT.sub("，", q))
        # A complete line ID may immediately follow a horizon, e.g. “3小时FDR-91”.
        forecast_text = LINE.sub("，", q)
        forecast = selection(forecast_text, previous)
    except ToolInputError as exc:
        return Plan({}, [], str(exc))
    line_error = ""
    multiple = False
    try:
        line = parse_line(q)
    except ToolInputError as exc:
        line, line_error = None, str(exc)
        multiple = isinstance(exc, MultipleLines)
    line_id = None if line_error else line or previous.get("line_id")
    live = requests_current(q)
    when = (
        dates[0]
        if dates
        else (current_frame if live else None if issue_day else previous.get("time"))
    )
    if cell is not None and (isinstance(cell, str) or not 0 <= cell <= MAX_CELL_ID):
        # Never substitute a previous cell, a line or the entire domain for invalid input.
        return Plan({}, [("query_grid_probability", {"time": when, "cell_id": cell})])
    intent = previous.get("intent", "")
    selected = any(pattern.search(forecast_text) for pattern in (PRODUCT, HEAD, HORIZON))
    # A single new timestamp changes the issue frame, not the source of the data.
    # An explicit observation window or a request for actuals overrides inheritance.
    history = re.search(r"实况|历史|实测|观测|实际|已发生|过去", q) or (span and span < 0)
    explicit_forecast = selected or re.search(r"预测|预报|预计", q) or ("起报" in q and not history)
    inherited_forecast = (
        (intent == "grid" or (intent in ("line", "joint", "rank") and previous.get("product")))
        and not history
        and not live
        and not span
        and len(dates) < 2
    )
    forecast_query = explicit_forecast or inherited_forecast
    aggregate = AGGREGATE.search(compact)
    quantity = aggregate or re.search(r"次数|强度|电流|多少次|几次", q)
    risk = re.search("风险|研判", q)
    joint = (
        "联合" in q
        or ("结合" in q and history)
        or ("报告" in q and history)
        or (risk and span and span < 0)
        or (intent in ("joint", "report") and selected and span and span < 0)
    )
    if history and explicit_forecast and not joint:
        return Plan({}, [], "请明确要查询历史实况、指定产品和预测头的预测，还是联合研判。")
    if explicit_forecast and not joint and re.search(r"活跃格|热点|正闪|负闪", q):
        return Plan({}, [], "请明确要查询的预测指标，可查格点概率、有落雷条件下的次数和强度。")
    if "报告" in q or (
        previous.get("intent") == "report"
        and span
        and span < 0
        and not re.search("联合|风险|研判|实况|落雷", q)
    ):
        intent = "report"
    elif re.search(
        r"措施|规程|建议|接地|避雷器|防雷条款|(?<![A-Za-z0-9])(?:M[0-9]{3}|K[0-9]{1,2})(?![A-Za-z0-9])",
        q,
        re.I,
    ):
        intent = "measures"
    elif not risk and not explicit_forecast and HOT_CELLS.search(q) and cell is None:
        intent = "lightning"
    elif RANK_REQUEST.search(q):
        intent = "rank"
    elif cell is not None and (joint or line):
        return Plan({}, [], "单格点和线路走廊是不同查询范围，请只指定一种。")
    elif cell is not None and history:
        return Plan({}, [], "实况落雷支持全域或线路走廊，请明确要查询的范围。")
    elif cell is not None:
        intent = "grid"
    elif OPTIONAL_GRID.search(compact) and risk and not re.search("全域|联合|实况|落雷", q):
        intent = "adaptive_line"
    elif joint:
        intent = "joint"
    elif (history or (span and not explicit_forecast)) and not risk and "概率" not in q:
        intent = "lightning"
    elif not risk and (
        "落雷概率" in q
        or (forecast_query and quantity)
        or (forecast_query and "落雷" in q and (explicit_forecast or intent == "grid"))
    ):
        intent = "grid"
    elif re.search("暴露杆塔|暴露塔数|暴露了多少基|多少基杆塔暴露", q):
        intent = "line"
    elif explicit_forecast and risk:
        intent = "line"
    elif re.search("落雷|实况", q) and (risk or "概率" in q):
        intent = "joint"
    elif "概率" not in q and re.search(r"活跃格|热点格点|正闪|负闪|雷电流", q):
        intent = "lightning"
    elif re.search("格点|概率|网格", q):
        intent = "grid"
    elif risk:
        intent = "line"
    elif re.search(r"落雷|实况|历史|热点", q) or (live and not intent):
        intent = "lightning"
    elif not (
        dates
        or issue_day
        or line
        or line_error
        or selected
        or live
        or "全域" in q
        or (span and intent == "lightning")
        or (intent == "lightning" and CORRIDOR.search(q))
    ):
        return Plan({}, [], "请说明要查询的落雷、格点、线路、措施或报告。", prompt_reason="unknown")
    if line_error and intent != "lightning":
        return Plan({}, [], line_error, prompt_reason="multiple" if multiple else "invalid")
    if intent == "lightning" and explicit_forecast:
        # A partial follow-up such as “那下一帧的预报呢？” must not reuse an AQ3 plan.
        return Plan({}, [], "请说明要查询的预测指标、产品和预测头。")
    if not intent:
        intent = "line" if line else ""
    if intent == "rank" or (intent != "lightning" and ("全域" in q or "全网" in q) and not line):
        line_id = None
    # Preserve explicit co-requests so a later duration reply cannot collapse
    # “措施并生成报告” into report-only.
    task_report = "报告" in q or "预警报告" in q
    task_measures = bool(re.search(r"措施|防雷建议|防雷措施|规程", q))
    prior_tasks = previous.get("decision_tasks") or []
    tasks = list(dict.fromkeys([*prior_tasks, *(
        ["report"] if task_report else []
    ), *(
        ["measures"] if task_measures else []
    )]))
    context = {"intent": intent, "line_id": line_id, "time": when, **forecast}
    if tasks:
        context["decision_tasks"] = tasks
    if issue_day and not when:
        context["issue_day"] = issue_day
    if intent in ("joint", "report"):
        if span and span > 0:
            return Plan(
                {}, [], "联合研判和报告只能使用起报前的实况，请说明起报前几小时及未来预测时长。"
            )
        if span:
            context["observation_minutes"] = span
        elif (
            not dates or not re.search("研判|报告", q) or previous.get("batch_lines")
        ) and previous.get("observation_minutes", 0) < 0:
            context["observation_minutes"] = previous["observation_minutes"]
    elif span and intent not in ("lightning", "measures"):
        return Plan({}, [], "请确认查询的是历史实况，还是某一预测时段的风险。")
    if intent == "report" and not line and "全域" not in q and "全网" not in q:
        if (CORRIDOR.search(q) and not re.search("该线路|这条|刚才|同一", q)) or (
            previous.get("intent") == "report" and previous.get("pending_scope") == "line"
        ):
            line_id = context["line_id"] = None
            context["pending_scope"] = "line"
    if intent == "grid":
        if cell is None and not line and "全域" not in q and not CORRIDOR.search(q):
            cell = previous.get("cell_id")
        context["cell_id"] = cell
        if cell is not None:
            context["line_id"] = None
        pending_line = previous.get("intent") == "grid" and previous.get("pending_scope") == "line"
        if (
            cell is None
            and not line_id
            and "全域" not in q
            and (CORRIDOR.search(q) or pending_line)
        ):
            context["pending_scope"] = "line"
    if live and not dates:
        if not current_frame:
            return Plan(
                context,
                [],
                "没有可用的当前回放帧，请先开始历史回放（SSE）或提供明确时间。",
                prompt_reason="no_frame",
            )
        try:
            frame = parse_time(current_frame)
            src = observations()
            if frame != align(frame) or not src.start <= frame < src.end:
                raise ToolInputError("当前帧不在可用范围。")
            context["time"] = when = frame.isoformat()
        except (ToolInputError, DataError):
            context["time"] = None
            return Plan(
                context, [], "当前回放帧未对齐、越界或数据不可用，请检查回放或提供明确时间。"
            )
    if not intent:
        return Plan(context, [], "请说明要查询的内容。")
    if len(dates) > 1 and intent != "lightning":
        return Plan({}, [], "该查询需要一个起报时刻，请指定一个时间。")
    # A single explicit issue time can use the published June short-range
    # product for operational summaries. Partial selections still need clarification.
    if (
        local and len(dates) == 1 and when and not live
        and (
            (intent == "rank" and not line and not tasks)
            or (intent == "joint" and line and "格点概率" in q and "实况" in q and not tasks)
            or (intent == "report" and not line_id and not context.get("pending_scope")
                and "预警报告" in q and "measures" not in tasks)
        )
        and not previous.get("batch_lines")
        and not context.get("product") and context.get("head") is None
        and not selected and not previous.get("pending_lookback")
        and not re.search(r"逐小时|逐段|指定产品|预测头|第.{1,3}头|未来|往后|半小时", q)
    ):
        from agent.local_forecasts import root

        from agent.monthly import enabled

        if enabled(root()):
            context.update(product="1h_3h", head=2)
            if intent in ("joint", "report"):
                context.setdefault("observation_minutes", -60)
    product, head = context.get("product"), context.get("head")
    if intent == "grid" and aggregate and forecast_query:
        return Plan(
            context,
            [],
            "各格点有落雷条件下的预测次数不能直接作为全域或走廊的落雷总数、频次。"
            "如需改查条件次数，请确认预测产品和预测头，例如双头第 2 头。",
            prompt_reason="confirm_metric",
        )
    if head is not None and not product:
        return Plan(context, [], "请说明该预测头所属产品，例如 3h_8。")
    if head is not None and head > HEAD_COUNTS[product]:
        context["head"] = None
        return Plan(
            context, [], f"{product} 的预测头须为 1 至 {HEAD_COUNTS[product]} 的整数，请重新指定。"
        )
    if head and when:
        try:
            options = forecast_args(context)
        except ToolInputError as exc:
            return Plan({}, [], str(exc))
    else:
        options = {}
    if intent == "measures":
        key = next(
            (
                x
                for x in (
                    "接地",
                    "避雷器",
                    "绝缘",
                    "巡视",
                    "登塔",
                    "跳闸",
                    "预警",
                    "改造",
                    "断线",
                    "抢修",
                    "检测",
                    "监测",
                )
                if x in q
            ),
            None,
        )
        if match := re.search(r"(?i)(?<![A-Za-z0-9])(M[0-9]{3}|K[0-9]{1,2})(?![A-Za-z0-9])", q):
            key = match[1].upper()
        args = {"line_id": line_id, "query": key}
        if when and local and line_id:
            args.update(as_of=when, **options)
        return Plan(context, [("search_measures", args)])
    if (
        intent in ("line", "joint", "adaptive_line") or context.get("pending_scope") == "line"
    ) and not line_id:
        return Plan(
            context,
            [],
            "请从台账选择线路，或输入完整线路编号。"
            if local
            else "请提供线路编号，例如 MOCK-LINE-001。",
        )
    if intent == "lightning":
        return plan_lightning(q, previous, context, dates, line, live, line_error, span)
    if not when:
        return Plan(
            context,
            [],
            "请补充起报时刻（北京时间），可从当前可用预测中选择。"
            if local
            else "请补充起报时刻，例如 2026-06-01 08:00（北京时间）。",
        )
    if product and head is None:
        return Plan(context, [], "请选择该产品的预测头，例如第 1 头。")
    if local and intent in ("line", "joint", "rank", "report", "grid", "adaptive_line"):
        try:
            moment = parse_time(when)
            if moment != align(moment):
                for key in ("time", "valid_start", "valid_end"):
                    context.pop(key, None)
                context["issue_day"] = moment.date().isoformat()
                context["requested_time"] = moment.isoformat()
                return Plan(
                    context,
                    [],
                    f"预测按 15 分钟起报，{moment:%H:%M:%S} 不在起报点上。请选择起报时刻。",
                    missing=("time",),
                    prompt_reason="unaligned",
                )
        except ToolInputError:
            context.pop("time", None)
            return Plan(
                context,
                [],
                "起报日期或时分无效，请重新选择。",
                missing=("time",),
                prompt_reason="bad_time",
            )
    if (
        local
        and not product
        and intent in ("grid", "line", "rank", "joint", "adaptive_line", "report")
    ):
        from agent.local_forecasts import root

        if root() is not None:
            return Plan(
                context,
                [],
                "请明确预测产品和预测头，例如 1h_24 第 1 头、3h_8 第 1 头或双头第 2 头。",
            )
    if intent in ("joint", "report") and not context.get("observation_minutes"):
        context["pending_lookback"] = True
        label = "联合研判" if intent == "joint" else "预警报告"
        return Plan(context, [], f"{label}需要统计起报前多久的实况落雷？", prompt_reason="lookback")
    if intent == "grid":
        steps = [
            (
                "query_grid_probability",
                {"time": when, "cell_id": cell, "line_id": context["line_id"], **options},
            )
        ]
    elif intent in ("line", "adaptive_line"):
        steps = [("assess_line_risk", {"time": when, "line_id": line_id, **options})]
        if re.search("暴露杆塔|暴露塔数|暴露了多少基|多少基杆塔暴露", q) and not risk:
            return Plan(context, steps, action="exposure")
        if intent == "adaptive_line":
            context["intent"] = "line"
            return Plan(
                context, steps, optional_step=("query_grid_probability", steps[0][1].copy())
            )
    elif intent == "rank":
        steps = [("rank_risk_lines", {"time": when, **options})]
    elif intent == "joint":
        try:
            dt = align(parse_time(when))
            start = (dt + timedelta(minutes=context["observation_minutes"])).isoformat()
            end = dt.isoformat()
            context.update(start_time=start, end_time=end)
        except (ToolInputError, OverflowError):
            start = end = when
        steps = [
            ("query_lightning", {"start_time": start, "end_time": end, "line_id": line_id}),
            ("assess_line_risk", {"time": when, "line_id": line_id, **options}),
            ("query_grid_probability", {"time": when, "line_id": line_id, **options}),
        ]
    elif intent == "report":
        options["lookback_minutes"] = -context["observation_minutes"]
        report_args = {"time": when, **options, **({"line_id": line_id} if line_id else {})}
        steps = []
        # An explicit co-request gets its own retrieval result. build_report
        # still performs its internally verified recommendation search, so the
        # report and standalone measures remain from the same frame.
        if "measures" in context.get("decision_tasks", []):
            steps.append(("search_measures", {
                "line_id": line_id,
                "as_of": when,
                "forecast": options.get("forecast"),
                "lookback_minutes": -context["observation_minutes"],
                "top_k": 3,
            }))
        steps.extend([("get_data_capabilities", {}), ("build_report", report_args)])
    else:
        return Plan({}, [], "请说明要查询的内容。")
    return Plan(context, steps)


def render_evidence(observations, *, sections=False):
    """Only approved labels and checked facts may appear in a composed reply."""
    labels = {
        "query_lightning": "实况落雷",
        "assess_line_risk": "线路研判",
        "query_grid_probability": "格点概率",
    }
    summaries = []
    for i, obs in enumerate(observations, 1):
        title = f"【{labels[obs['tool']]} E{i}】\n" if sections else ""
        summaries.append(title + obs["summary"])
    notes = dict.fromkeys(n for obs in observations for n in obs["caveats"] if n != usage_note())
    return "\n".join([*summaries, *notes])


class RulePlanner:
    """Review each observation before allowing the next tool to run."""

    def chat(self, state):
        plan = state["plan"]
        observations = state["evidence"]
        if plan.prompt:
            return AIMessage(content=plan.prompt)
        if state["problem"]:
            lines = []
            if state["decision"] == "partial":
                lines.append("仅有部分证据，无法完成联合研判。")
                lines.append(render_evidence(observations))
            return AIMessage(content="\n".join([*lines, state["problem"]]))
        step = state["remaining"][0] if state["remaining"] else offered_step(state)
        if step and (state["remaining"] or observations[-1]["data"]["exposed_towers"] > 0):
            tool, args = step
            return AIMessage(
                content="", tool_calls=[{"name": tool, "args": args, "id": uuid4().hex}]
            )
        if plan.refuse:
            if plan.action == "hourly_capability":
                heads = observations[-1]["data"].get("available_heads", {}).get("1h_24", [])
                if heads:
                    return AIMessage(
                        content=f"已核对能力。逐小时产品当前有 {len(heads)} 个可用预测头。只能逐段查询，不能一次输出全部 24 段预报。可改问“指定起报时刻的 1h_24 第 {heads[0]} 头全域概率”。"
                    )
                return AIMessage(
                    content="已核对能力。当前未接入可用的逐小时预测，可改查指定时段的历史落雷。"
                )
            if target := plan.context.get("line_id"):
                caps = observations[-1]["data"]
                line = target if target in caps["line_ids"] else "该线路"
                topic = (
                    "风险如何"
                    if "assess_line_risk" in caps["available_tools"]
                    else "落雷次数是多少"
                )
                return AIMessage(content=plan.refuse + f"可以改问“{line} 的走廊{topic}？”")
            return AIMessage(content=plan.refuse)
        if observations and observations[-1]["tool"] == "build_report":
            return AIMessage(content=observations[-1]["data"]["markdown"])
        return AIMessage(content=render_evidence(observations))
