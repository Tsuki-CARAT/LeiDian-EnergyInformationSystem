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
    ToolInputError,
    align,
    data_source,
    observations,
    parse_time,
    usage_note,
)
from agent.forecast import HEAD, HEAD_COUNTS, HORIZON, PRODUCT, forecast_args, selection

# Require a real boundary after a value. A decimal point is part of the token.
DELIMITERS = r"\s，。！？、,;；?!（）()\u4e00-\u9fff~～—–"
BOUNDARY = rf"(?=$|[{DELIMITERS}])"
CELL_VALUE = re.compile(rf"[^{DELIMITERS}]+|[零〇一二三四五六七八九十百千万负点]+")
CLOCK = r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?"
TIME = re.compile(
    rf"(?<![A-Za-z0-9_.+-])\d{{4}}-\d{{2}}-\d{{2}}[T ]{CLOCK}"
    rf"(?:Z|[+-]\d\d:\d\d)?{BOUNDARY}"
)
SHORT_END = re.compile(rf"{CLOCK}{BOUNDARY}")
# A space-separated date and two clock readings are local chat shorthand.
# Keep ISO timestamps with T and explicitly paired offset timestamps intact.
COMPACT_WINDOW = re.compile(
    rf"(?P<start>\d{{4}}-\d{{2}}-\d{{2}} {CLOCK})-\s*(?P<end>{CLOCK}){BOUNDARY}"
)
RANGE = re.compile(r"\s*(?:至|到|~|～|—|–|-)\s*")
LINE_PREFIX = re.compile(r"MOCK-LINE-|FDR-", re.I)
LINE = re.compile(rf"(?<![A-Z0-9_.-])(?:{LINE_PREFIX.pattern})[A-Z0-9_-]+{BOUNDARY}", re.I)
CORRIDOR = re.compile(r"线路|走廊|馈线")
PREVIOUS_HOUR = re.compile(r"(?:前|过去)\s*[一1]\s*个?小时")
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
        example = "FDR-05" if data_source() == "local" else "MOCK-LINE-001"
        raise ToolInputError(f"线路编号格式有误，请提供完整编号，例如 {example}。")
    identifiers = {line.upper() for line in lines}
    if len(identifiers) > 1:
        raise ToolInputError("请指定一条要查询的线路。")
    if not identifiers and "线路编号" in query:
        raise ToolInputError("无法识别线路编号，请提供台账中的完整编号。")
    return next(iter(identifiers), None)


def parse_times(query: str) -> list[str]:
    """An explicit range needs both endpoints. A short end uses the start date."""
    if len(re.findall(r"\d{4}-\d{2}-\d{2}[T ]", query)) == 1:
        query = COMPACT_WINDOW.sub(r"\g<start> 至 \g<end>", query)
    dates = []
    remaining = query
    start = TIME.search(query)
    if start:
        dates.append(start[0])
        tail = query[start.end() :]
        separator = RANGE.match(tail)
        if separator:
            value = tail[separator.end() :]
            if end := TIME.match(value):
                dates.append(end[0])
            elif end := SHORT_END.match(value):
                if re.search(r"Z|[+-]\d\d:\d\d$", start[0]):
                    raise ToolInputError("开始时间包含时区，请提供带时区的完整结束时间。")
                hour, rest = end[0].split(":", 1)
                dates.append(f"{start[0][:10]} {hour.zfill(2)}:{rest}")
            else:
                raise ToolInputError("结束时间不完整，请提供有效时分，例如 08:15。")
            tail = value[end.end() :]
        elif second := TIME.search(tail):
            dates.append(second[0])
            tail = tail[: second.start()] + "，" + tail[second.end() :]
        remaining = query[: start.start()] + "，" + tail
    if re.search(r"\d{4}[-/]\d|\d{1,2}[:：]|(?:至|到|~|～)\s*\d", remaining):
        raise ToolInputError("时间不完整，请补充日期和时分，例如 2026-06-01 08:00 至 08:15。")
    return dates


def plan_lightning(q, previous, context, dates, line, live, line_error):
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
    reuse_joint = not dates and not live and previous.get("intent") == "joint"
    previous_hour = PREVIOUS_HOUR.search(q) or (pending and previous.get("pending_previous_hour"))
    if not end and when and previous_hour and not reuse_joint:
        try:
            anchor = align(parse_time(when))
            when, end = (anchor - timedelta(hours=1)).isoformat(), anchor.isoformat()
        except (ToolInputError, OverflowError):
            return Plan({}, [], "请提供有效的起报时刻或实况起止时间。")
    elif live and not dates:
        try:
            end = (align(parse_time(when)) + STEP).isoformat()
        except (ToolInputError, OverflowError):
            return Plan({}, [], "请提供有效的落雷查询时间。")
    elif reuse_joint:
        # The issue time anchors the forecast. Its observation ends at the aligned frame.
        when, end = previous.get("start_time"), previous.get("end_time")
        try:
            anchor = align(parse_time(context["time"]))
            if parse_time(end) != anchor or parse_time(when) != anchor - timedelta(hours=1):
                raise ToolInputError("实况时段与起报时刻不一致。")
        except (ToolInputError, OverflowError):
            return Plan({}, [], "上次联合研判的实况时段不明确，请提供完整起止时间。")
    elif not dates and previous.get("intent") == "lightning":
        end = previous.get("end_time")
        # Preserve the original requested_time spelling on ordinary AQ3 follow-ups.
        # After a joint turn, time is still the issue time, not the observation start.
        if start := previous.get("start_time"):
            try:
                if parse_time(start) != parse_time(when):
                    anchor = align(parse_time(when))
                    if parse_time(end) != anchor or parse_time(start) != anchor - timedelta(
                        hours=1
                    ):
                        return Plan({}, [], "实况与起报时刻不一致，请补充完整起止时间。")
                    when = start
            except (ToolInputError, OverflowError):
                return Plan({}, [], "请补充有效的实况起止时间。")
        if when and not end and not pending:
            return Plan({}, [], "上次落雷查询的结束时间不明确，请补充完整起止时间。")

    if (scope != "area" and not context["line_id"]) or not when:
        context.update(pending_scope=scope, start_time=when, end_time=end)
        if previous_hour and not when:
            context["pending_previous_hour"] = True
        if scope != "area" and not context["line_id"]:
            return Plan(context, [], line_error or "请提供要查询的线路编号。")
        if previous_hour:
            return Plan(context, [], "请补充要往前查询一小时的截止时刻，例如 2026-06-15 12:45。")
        return Plan(context, [], "请补充落雷查询的起始时间，例如 2026-06-15 11:45。")

    args = {"start_time": when, "end_time": end}
    steps = []
    if scope in ("area", "both"):
        steps.append(("query_lightning", dict(args, line_id=None)))
    if scope in ("line", "both"):
        steps.append(("query_lightning", dict(args, line_id=context["line_id"])))
    return Plan(context, steps)


def requests_current(query: str) -> bool:
    return any(word in query for word in ("当前", "现在", "实时", "本帧", "这一帧", "此帧"))


def make_plan(query: str, previous: dict, current_frame: str | None = None) -> Plan:
    """Collect explicit slots, ask before guessing, and plan only supported actions."""
    q = query.strip()
    # Translate the dashboard's Chinese window labels before normal slot validation.
    q = re.sub(r"短临预测\s*未来([13])小时", r"双头未来\1小时", q)
    q = re.sub(r"逐小时预测\s*第(\d+)小时", r"1h_24 第\1头", q)

    def segment(match):
        start, end = map(int, match.groups())
        if end == start + 3 and start % 3 == 0:
            return f"3h_8 第{end // 3}头"
        return match[0]

    q = re.sub(r"三小时分段预测\s*未来(\d+)[–-](\d+)小时", segment, q)
    local = data_source() == "local"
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
    try:
        dates = parse_times(PRODUCT.sub("，", q))
        cell = parse_cell(PRODUCT.sub("，", q))
        # A complete line ID may immediately follow a horizon, e.g. “3小时FDR-91”.
        forecast_text = LINE.sub("，", q)
        forecast = selection(forecast_text, previous)
    except ToolInputError as exc:
        return Plan({}, [], str(exc))
    line_error = ""
    try:
        line = parse_line(q)
    except ToolInputError as exc:
        line, line_error = None, str(exc)
    line_id = None if line_error else line or previous.get("line_id")
    live = requests_current(q)
    when = dates[0] if dates else (current_frame if live else previous.get("time"))
    if cell is not None and (isinstance(cell, str) or not 0 <= cell <= MAX_CELL_ID):
        # Never substitute a previous cell, a line or the entire domain for invalid input.
        return Plan({}, [("query_grid_probability", {"time": when, "cell_id": cell})])
    intent = previous.get("intent", "")
    selected = any(pattern.search(forecast_text) for pattern in (PRODUCT, HEAD, HORIZON))
    # A single new timestamp changes the issue frame, not the source of the data.
    # An explicit observation window or a request for actuals overrides inheritance.
    history = re.search(r"实况|历史|实测|观测|实际|已发生|过去", q) or PREVIOUS_HOUR.search(q)
    explicit_forecast = selected or re.search(r"预测|预报|预计", q) or ("起报" in q and not history)
    inherited_forecast = (
        (intent == "grid" or (intent in ("line", "joint", "rank") and previous.get("product")))
        and not history
        and not live
        and len(dates) < 2
    )
    forecast_query = explicit_forecast or inherited_forecast
    aggregate = AGGREGATE.search(compact)
    quantity = aggregate or re.search(r"次数|强度|电流|多少次|几次", q)
    risk = re.search("风险|研判", q)
    joint = "联合" in q or ("结合" in q and history)
    if history and explicit_forecast and not joint:
        return Plan({}, [], "请明确要查询历史实况、指定产品和预测头的预测，还是联合研判。")
    if explicit_forecast and not joint and re.search(r"活跃格|热点|正闪|负闪", q):
        return Plan({}, [], "请明确要查询的预测指标，可查格点概率、有落雷条件下的次数和强度。")
    if "报告" in q:
        intent = "report"
    elif re.search(r"措施|规程|建议|接地|避雷器", q):
        intent = "measures"
    elif re.search(r"排行|排名|哪些线路|重点值守", q):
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
    elif history and not risk and "概率" not in q:
        intent = "lightning"
    elif not risk and (
        "落雷概率" in q
        or (forecast_query and quantity)
        or (forecast_query and "落雷" in q and (explicit_forecast or intent == "grid"))
    ):
        intent = "grid"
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
        or line
        or line_error
        or selected
        or live
        or "全域" in q
        or (intent == "lightning" and CORRIDOR.search(q))
    ):
        return Plan({}, [], "请说明要查询的落雷、格点、线路、措施或报告。")
    if line_error and intent != "lightning":
        return Plan({}, [], line_error)
    if intent == "lightning" and explicit_forecast:
        # A partial follow-up such as “那下一帧的预报呢？” must not reuse an AQ3 plan.
        return Plan({}, [], "请说明要查询的预测指标、产品和预测头。")
    if not intent:
        intent = "line" if line else ""
    if intent != "lightning" and "全域" in q and not line:
        line_id = None
    context = {"intent": intent, "line_id": line_id, "time": when, **forecast}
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
            return Plan(context, [], "没有可用的当前回放帧，请先开始回放或提供明确时间。")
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
    product, head = context.get("product"), context.get("head")
    if intent == "grid" and aggregate and forecast_query:
        return Plan(
            context,
            [],
            "各格点有落雷条件下的预测次数不能直接作为全域或走廊的落雷总数、频次。"
            "如需改查条件次数，请确认预测产品和预测头，例如双头第 2 头。",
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
        key = next((x for x in ("接地", "避雷器", "绝缘", "巡视") if x in q), None)
        return Plan(context, [("search_measures", {"line_id": line_id, "query": key})])
    if (
        intent in ("line", "joint", "adaptive_line") or context.get("pending_scope") == "line"
    ) and not line_id:
        return Plan(
            context,
            [],
            "请提供线路编号，例如 FDR-05。" if local else "请提供线路编号，例如 MOCK-LINE-001。",
        )
    if intent == "lightning":
        return plan_lightning(q, previous, context, dates, line, live, line_error)
    if not when:
        return Plan(context, [], "请补充起报时刻，例如 2026-06-01 08:00（北京时间）。")
    if product and head is None:
        return Plan(context, [], "请选择该产品的预测头，例如第 1 头。")
    if local and not product and intent in ("grid", "line", "rank", "joint", "adaptive_line"):
        from agent.local_forecasts import root

        if root() is not None:
            return Plan(
                context,
                [],
                "请明确预测产品和预测头，例如 1h_24 第 1 头、3h_8 第 1 头或双头第 2 头。",
            )
    if intent == "grid":
        steps = [
            (
                "query_grid_probability",
                {"time": when, "cell_id": cell, "line_id": context["line_id"], **options},
            )
        ]
    elif intent in ("line", "adaptive_line"):
        steps = [("assess_line_risk", {"time": when, "line_id": line_id, **options})]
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
            start = (dt - timedelta(hours=1)).isoformat()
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
        steps = [
            ("get_data_capabilities", {}),
            (
                "build_report",
                {"time": when, **options, **({"line_id": line_id} if line_id else {})},
            ),
        ]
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
