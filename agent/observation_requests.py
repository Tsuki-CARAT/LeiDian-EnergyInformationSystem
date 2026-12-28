"""Extract scopes and time ranges before reducing a question to a single set of slots."""

import re
from datetime import timedelta

from agent.data_provider import ToolInputError, normalize_midnight, parse_time
from agent.durations import DURATION, duration_label, number, observation_span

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


# A day qualifier on a clock is resolved against its own boundary, never the PC date.
REL_DAY = r"当天|当日|同一天|同日|今天|次日|翌日|隔天|明天|后天|前一天|前一日|昨天|前天|第[一二两三四五六七八九十\d]+天|[一二两三四五六七八九十\d]+天[后前]"
DATE = r"\d{4}-\d{2}-\d{2}"
SHORT_DATE = r"(?:\d{1,2}月)?\d{1,2}[日号]"
END_PREFIX = (
    r"(?:请|麻烦|那就|就|我想|我要)?(?:帮我)?(?:一直|统计|查询|算|只查|查|延长|延续|调整)?"
    r"(?:结束|截止|截至)?(?:时间|日期|时刻)?(?:改成|改为|改)?(?:为|是|于)?(?:截至|截止)?(?:到|至)?"
)
BOUND_CLOCK = rf"(?:{TIME.pattern}|(?:(?:{REL_DAY}|{SHORT_DATE})\s*)?{CLOCK}{BOUNDARY})"


def resolve_clock(value, anchor):
    """Convert an explicit relative clock into an absolute Beijing timestamp."""
    if TIME.fullmatch(value):
        return value
    match = re.fullmatch(rf"(?P<day>{REL_DAY}|{SHORT_DATE})?\s*(?P<clock>{CLOCK})", value)
    if not match:
        raise ToolInputError("请补充具体日期和时刻。")
    base = parse_time(anchor).date()
    day = match["day"] or ""
    delta = {
        "次日": 1,
        "翌日": 1,
        "隔天": 1,
        "明天": 1,
        "后天": 2,
        "前一天": -1,
        "前一日": -1,
        "昨天": -1,
        "前天": -2,
    }.get(day, 0)
    try:
        if day.startswith("第"):
            n = number(day[1:-1])
            if n < 1:
                raise ValueError
            delta = n - 1
        elif day.endswith(("天后", "天前")):
            delta = number(day[:-2]) * (1 if day.endswith("后") else -1)
        elif re.fullmatch(SHORT_DATE, day):
            month, _, date = day[:-1].rpartition("月")
            base = base.replace(month=int(month or base.month), day=int(date))
        base += timedelta(days=delta)
    except (ValueError, OverflowError):
        raise ToolInputError("无法确定日期，请核对月、日和相对天数。") from None
    hour, rest = match["clock"].split(":", 1)
    return normalize_midnight(f"{base} {hour.zfill(2)}:{rest}")


def normalize_ranges(text):
    # A second clause can omit the year when the question supplies just one.
    years = {d[:4] for d in re.findall(DATE, text)}
    if len(years) == 1:
        year = next(iter(years))
        text = re.sub(
            r"(?<![\d年])(\d{1,2})月(\d{1,2})[日号]\s*",
            lambda m: f"{year}-{int(m[1]):02}-{int(m[2]):02} ",
            text,
        )
    # Normalize full timestamps before resolving relative days or identifying a cutoff.
    if "24:" in text:
        text = TIME.sub(lambda m: normalize_midnight(m[0]), text)

    # Date-only ranges include the complete last date. Timestamp ranges remain half-open.
    def calendar_range(m):
        first, last = m["a"], m["b"]
        if not re.fullmatch(DATE, last):
            last = resolve_clock(last + " 00:00", first + " 00:00")[:10]
        try:
            stop = parse_time(last + " 00:00") + timedelta(days=1)
        except OverflowError:
            raise ToolInputError("日期越界，请核对截止日。") from None
        return f"{first} 00:00 至 {stop:%Y-%m-%d} 00:00"

    text = re.sub(
        rf"(?P<a>{DATE})\s*(?:到|至|~|～|—|–)\s*(?P<b>{DATE}|{SHORT_DATE})(?!\d|T|\s*{CLOCK})",
        calendar_range,
        text,
    )

    def dated_end(m):
        a, b = m["a"], m["b"]
        return a + " 至 " + resolve_clock(b, a)

    return re.sub(
        rf"(?P<a>{TIME.pattern})\s*(?:起|开始)?\s*(?:到|至|~|～|—|–)\s*(?P<b>(?:{REL_DAY}|{SHORT_DATE})\s*{CLOCK}{BOUNDARY})",
        dated_end,
        text,
    )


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
            if next_day := re.match(r"(?:次日|第二天|翌日)\s*(" + CLOCK + r")" + BOUNDARY, value):
                if re.search(r"Z|[+-]\d\d:\d\d$", start[0]):
                    raise ToolInputError("开始时间包含时区，请提供完整的结束时间。")
                try:
                    day = parse_time(start[0]) + timedelta(days=1)
                except OverflowError:
                    raise ToolInputError("结束时间越界，请核对日期。") from None
                hour, rest = next_day[1].split(":", 1)
                dates.append(f"{day:%Y-%m-%d} {hour.zfill(2)}:{rest}")
                end = next_day
            elif end := TIME.match(value):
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
        raise ToolInputError("时间不完整，请补充日期和时分，格式为 YYYY-MM-DD HH:MM。")
    return [normalize_midnight(value) for value in dates]


# A range counts as one temporal expression, even when it spans midnight.
INTERVAL = re.compile(
    rf"(?P<first>{TIME.pattern}|(?<![\d:]){CLOCK}{BOUNDARY})"
    rf"(?:{RANGE.pattern}(?P<last>{TIME.pattern}|(?:(?:次日|翌日|第二天)\s*)?{CLOCK}{BOUNDARY}))?"
)
SCOPE = re.compile(rf"全域|{LINE.pattern}", re.I)
NOT_OBSERVATION = re.compile(
    r"预测|预报|概率|风险|预警|研判|报告|排行|排名|措施|建议|规程|第\s*\d+\s*头|双头|格点\s*\d|网格\s*\d|cell_id|当前|此帧|本帧|实时|现在",
    re.I,
)


def normalize_question(text):
    """Normalize familiar date and scope variants without changing ISO timestamps."""

    text = text.translate(str.maketrans("０１２３４５６７８９：", "0123456789:"))
    # Accept the common zero-padded shorthand ``FDR 01`` before intent
    # detection. Do not normalize arbitrary IDs such as ``FDR 92`` because
    # those must still pass the normal complete-ID and ledger validation.
    text = re.sub(
        r"(?<![A-Z0-9])FDR[\s_-]*(0\d+)(?![A-Z0-9])",
        r"FDR-\1",
        text,
        flags=re.I,
    )
    text = re.sub(r"(?<=\d)\s*:\s*(?=\d)", ":", text)
    text = re.sub(
        r"(?<![\d.])(\d{4})([-/.])(\d{1,2})\2(\d{1,2})(?!\d)",
        lambda m: f"{m[1]}-{int(m[3]):02}-{int(m[4]):02}",
        text,
    )

    def chinese_date(match):
        try:
            return f"{number(match[1])}月{number(match[2])}日"
        except ValueError:
            return match[0]

    text = re.sub(
        r"([一二三四五六七八九十\d]{1,2})月([一二三四五六七八九十\d]{1,3})[日号]",
        chinese_date,
        text,
    )
    text = re.sub(
        r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})[日号]\s*",
        lambda m: f"{m[1]}-{int(m[2]):02}-{int(m[3]):02} ",
        text,
    )
    text = re.sub(r"(?<=\d{4}-\d{2}-\d{2})\s+(?=\d{1,2}[:点时])", " ", text)

    text = re.sub(r"(?:早晨|清晨|早间)(?=[0-9一二两三四五六七八九十])", "早上", text)
    text = re.sub(r"(?<=\d{4}-\d{2}-\d{2})(?=早上|上午|中午|下午|晚上|凌晨|傍晚)", " ", text)
    text = re.sub(
        r"(早上|上午|中午|下午|晚上|凌晨|傍晚)\s+(?=[\d一二两三四五六七八九十])", r"\1", text
    )
    text = re.sub(r"(?<=\d)\s+点", "点", text)
    text = re.sub(r"(?<=[\d零一二两三四五六七八九十])(?:点钟|点整|时整)", "点", text)
    text = re.sub(r"(?<=\d{2}:\d{2})整", "", text)
    text = re.sub(
        rf"({DATE}|{SHORT_DATE}|{REL_DAY})\s*(?:日末|当天结束|结束(?!时间|时刻)时?)",
        r"\1 24:00",
        text,
    )
    text = re.sub(
        r"(?<=[\d零一二两三四五六七八九十])时(?=$|[，。！？\s]|结束|为止|截止|开始|起|至|到|全域|走廊|落雷|的|之前|止|计算|统计)",
        "点",
        text,
    )
    text = re.sub(
        rf"({REL_DAY}|{SHORT_DATE})\s*的\s*(?=早上|上午|中午|下午|晚上|凌晨|傍晚|\d{{1,2}}[:点])",
        r"\1 ",
        text,
    )

    def chinese_hour(match):
        try:
            h = number(match[1])
        except ValueError:
            return match[0]
        return f"{h}点"

    text = re.sub(
        r"(?<![\d.])([零一二两三四五六七八九十]{1,3})点(?![零一二两三四五六七八九十])",
        chinese_hour,
        text,
    )

    def spoken_clock(match):
        period, hour, minute = match.groups()
        h = int(hour)
        if period == "中午" and 1 <= h <= 2:
            h += 12
        if period in ("下午", "晚上", "傍晚") and h < 12:
            h += 12
        if h == 12:
            if period == "凌晨":
                h = 0
            elif period == "晚上":
                h = 24
        return f"{h:02}:" + ("30" if minute == "半" else (minute or "00").rstrip("分").zfill(2))

    text = re.sub(
        r"(?<!格点)(?<!网格)(?<![\d-])(上午|早上|中午|下午|晚上|傍晚|凌晨)?(\d{1,2})点(半|\d{1,2}分?)?(?!\d|钟|格)",
        spoken_clock,
        text,
    )
    text = re.sub(
        r"(?<!\d)(\d{1,2})[点时](\d{1,2})分(?!钟)", lambda m: f"{int(m[1]):02}:{int(m[2]):02}", text
    )
    text = re.sub(r"(早上|上午|中午|下午|晚上|凌晨|傍晚)(\d{1,2}):(\d{2})", spoken_clock, text)
    text = re.sub(rf"({DATE}|{SHORT_DATE})\s*从\s*(?={CLOCK})", r"\1 ", text)
    text = re.sub(r"(?<=\d{4}-\d{2}-\d{2} )(\d):", r"0\1:", text)
    text = re.sub(r"(?<=\d{2}:\d{2})-(?=次日|第二天|翌日)", " 至 ", text)
    if re.search("落雷|雷击|实况|正闪|负闪|全域|走廊", text) and not NOT_OBSERVATION.search(text):
        # Shared unit shorthand, e.g. “全域和走廊分别查三和八小时”.
        if "分别" in text:
            text = re.sub(
                r"(?<![\d:\-])(\d+|[一二两三四五六七八九十]+)\s*(和|、|与|及)\s*(\d+|[一二两三四五六七八九十]+)\s*(小时|分钟)",
                r"\1\4\2\3\4",
                text,
            )
        text = re.sub("全区域|整个区域|全区|全网|全市", "全域", text)
        text = re.sub(r"(?<=\d)小时(?=FDR-)", "小时 ", text)
        text = re.sub(r"(?<=\d)h(?=FDR-)", "h ", text, flags=re.I)
        text = re.sub(r"(?<=\d{2}:\d{2})(?=FDR-)", " ", text, flags=re.I)
    return text


def _anchors(text, fallback):
    matches = list(INTERVAL.finditer(text))
    full = [m["first"] for m in matches if TIME.fullmatch(m["first"])]
    day = (full[0] if full else fallback or "")[:10]
    anchors = []
    for m in matches:
        first = m["first"]
        if TIME.fullmatch(first):
            day = first[:10]
        else:
            if not day:
                raise ToolInputError("请补充实况查询的日期。")
            first = day + " " + first.zfill(5)
        pair = parse_times(first + (" 至 " + m["last"] if m["last"] else ""))
        anchors.append((m.start(), pair))
    return anchors


def _spans(text):
    matches = list(DURATION.finditer(text))
    spans = []
    for i, match in enumerate(matches):
        # Preserve qualifiers and invalid syntax next to each value for the single-window validator.
        start = matches[i - 1].end() if i else 0
        end = match.end() if i + 1 < len(matches) else len(text)
        spans.append((match.start(), observation_span(text[start:end], anchored=True)))
    return spans


def _resume(text, old):
    """Select prior windows by scope. A new line may inherit a single corridor's window."""
    names = [m[0].upper() for m in SCOPE.finditer(text)]
    spans = list(DURATION.finditer(TIME.sub(" ", LINE.sub(" ", text))))
    if len(names) > 1 or len(spans) > 1 or re.search(r"FDR|MOCK", LINE.sub(" ", text), re.I):
        return None
    dates = parse_times(text)
    if len(dates) > 1 or (dates and names and not any(r.get("needs_line") for r in old)):
        return None
    if (
        not names
        and not spans
        and not dates
        and not re.search(r"走廊|线路|实况|落雷|重复|重新|上一轮|再查", text)
    ):
        return None
    rows = [dict(r) for r in old]
    if names:
        target = None if names[0] == "全域" else names[0]
        missing = [r for r in rows if r.get("needs_line")]
        if missing and target:
            for r in missing:
                r.update(line_id=target)
                r.pop("needs_line")
        else:
            selected = [r for r in rows if r.get("line_id") == target]
            if not selected and target:
                lines = [r for r in rows if r.get("line_id")]
                if len(lines) == 1:
                    selected = [dict(lines[0], line_id=target)]
            rows = selected
    elif CORRIDOR.search(text):
        rows = [r for r in rows if r.get("line_id") or r.get("needs_line")]
    if not rows:
        return None
    span = observation_span(TIME.sub(" ", LINE.sub(" ", text)), anchored=True)
    for row in rows:
        if dates:
            if row.get("end_time"):
                length = parse_time(row["end_time"]) - parse_time(row["time"])
                row["end_time"] = (parse_time(dates[0]) + length).isoformat()
            row["time"] = dates[0]
        if span:
            row.pop("end_time", None)
            row["minutes"] = (
                -span if row.get("minutes", 0) < 0 and span > 0 and "起" not in text else span
            )
    return rows


def _group_values(text, names, values):
    """Only share a local modifier when a clause clearly groups multiple targets."""
    if len(values) <= 1 or len(values) >= len(names):
        return values
    cuts = [m.start() for m in re.finditer(r"[,，;；。\n]|并统计|同时|另外|再查", text)]

    def group(position):
        return sum(cut < position for cut in cuts)

    slots = {group(p): v for p, v in values}
    if len(slots) != len(values) or any(group(p) not in slots for p, _ in names):
        return values
    return [(p, slots[group(p)]) for p, _ in names]


DAY_ONLY = re.compile(r"(?<![\d./-])\d{4}-\d{2}-\d{2}(?!\d|T|\s*\d{1,2}[:：])")
WHOLE_DAY = re.compile(r"全天|全日|整天|一整天|一整日|这一天|当天|当日|24\s*小时|二十四小时")
PARTS = re.compile(r"(?:[，,；;。\n]+|并且|并(?:统计|查询|查|看)|同时|另外|以及|再(?:统计|查|看))")


def _scope(row):
    if row.get("needs_line"):
        return "走廊"
    return row["line_id"] + " 走廊" if row.get("line_id") else "全域"


# One endpoint has a date but no clock. Keep the other endpoint on the same
# scope and wait for the missing clock instead of borrowing another interval.
MISSING_START = re.compile(rf"(?P<day>{DATE})\s*(?:起|开始)?{RANGE.pattern}(?P<end>{BOUND_CLOCK})")
MISSING_END = re.compile(
    rf"(?P<start>{TIME.pattern})\s*(?:起|开始)?{RANGE.pattern}(?P<day>{DATE}|{SHORT_DATE}|{REL_DAY})(?!\d|T|\s*{CLOCK})"
)


def _partial_range(part):
    if m := MISSING_START.search(part):
        day = m["day"]
        start = day + " 00:00"
        parse_time(start)
        end = resolve_clock(m["end"], start)
        parse_time(end)
        slots = dict(calendar_day=day, end_time=end)
    elif m := MISSING_END.search(part):
        start = m["start"]
        day = requested_end_day(m["day"], start)
        slots = dict(calendar_day=start[:10], time=start, end_day=day)
    else:
        return None
    rest = part[: m.start()] + " " + part[m.end() :]
    if DAY_ONLY.search(rest) or SHORT_END.search(rest) or DURATION.search(rest):
        raise ToolInputError("同一范围内还有其他时间条件，请确认这一范围的起止时刻。")
    return slots


def _day_rows(text, previous):
    """A date belongs to its own clause, never borrow a neighbouring duration."""
    if (
        not DAY_ONLY.search(text)
        and not MISSING_END.search(text)
        and not re.search("全天|整天|这一天|全日|当天|当日", text)
    ):
        return None
    if (
        not re.search("实况|落雷|雷击|全域|走廊|历史|正闪|负闪|观测", text)
        and previous.get("intent") != "lightning"
    ):
        return None
    if re.search(r"FDR|MOCK", LINE.sub("", text), re.I):
        return None
    dates = list(re.finditer(r"\d{4}-\d{2}-\d{2}", text))
    if not dates and not previous.get("time"):
        return None
    default_day = dates[0][0] if dates else previous["time"][:10]
    # Keep punctuation inside a clause when a date precedes its subject.
    chunks = [x.strip() for x in PARTS.split(text) if x.strip()]
    if len(chunks) > 1 and not all(SCOPE.search(x) or CORRIDOR.search(x) for x in chunks):
        chunks = [text]
    if len(chunks) == 1 and len(SCOPE.findall(text)) > 1:
        # “时间 范围 和 时间 范围” or “范围 时间 和 范围 时间”.
        parts = re.split(r"和|与|及|并", text)
        if len(parts) > 1 and all(
            SCOPE.search(x)
            and (
                re.search(r"\d{4}-", x)
                or WHOLE_DAY.search(x)
                or DURATION.search(x)
                or SHORT_END.search(x)
            )
            for x in parts
        ):
            chunks = parts
    rows = []
    for part in chunks:
        names = [m[0].upper() if m[0] != "全域" else None for m in SCOPE.finditer(part)]
        needs_line = not names and bool(CORRIDOR.search(part))
        if not names:
            names = [None if needs_line or len(chunks) > 1 else previous.get("line_id")]
        if partial := _partial_range(part):
            for name in names:
                row = dict(partial, line_id=name)
                if needs_line:
                    row["needs_line"] = True
                rows.append(row)
            continue
        bare = DAY_ONLY.findall(part)
        if len(bare) > 1 or (bare and TIME.search(part)):
            raise ToolInputError("识别到多个日期，请说明每个日期对应全域还是哪条线路走廊。")
        day = bare[0] if bare else default_day
        try:
            parse_time(day + " 00:00")
        except ToolInputError:
            raise ToolInputError(f"{day} 不是有效日期，请核对年月日。") from None
        clean = DAY_ONLY.sub(" ", part)
        if not TIME.search(clean):
            clean = re.sub(
                r"(?<![\d:])" + CLOCK + BOUNDARY,
                lambda m: day + " " + m[0].zfill(5),
                clean,
                count=1,
            )
        times = parse_times(clean)
        whole = WHOLE_DAY.search(part)
        if whole and times and not re.search(r"24\s*小时|二十四小时", part):
            if re.search("全天|整天|这一天|全日", part):
                raise ToolInputError(
                    f"{day} 同时写了全天和具体时刻。请明确哪个范围按全天统计，哪个范围按时段统计。"
                )
        if not times and re.search(
            r"凌晨|上午|下午|傍晚|晚上|中午|早上|\d+\s*[点时](?!间)|\d{1,2}[:：]", clean
        ):
            raise ToolInputError(
                f"{day} 的具体时段还不清楚，请写出开始和结束时刻，例如 08:00 至 12:00。"
            )
        duration = observation_span(
            TIME.sub(" ", LINE.sub(" ", re.sub("这一天|一整天|一整日", "全天", clean))),
            anchored=True,
        )
        for name in names:
            row = {"line_id": name}
            if needs_line:
                row["needs_line"] = True
            if times:
                row["time"] = times[0]
                if len(times) == 2:
                    if duration and parse_time(times[1]) - parse_time(times[0]) != timedelta(
                        minutes=abs(duration)
                    ):
                        raise ToolInputError(f"{_scope(row)}的起止时刻与时长不一致，请核对。")
                    row["end_time"] = times[1]
                else:
                    if duration:
                        row["minutes"] = duration
                    else:
                        row["calendar_day"] = times[0][:10]
            elif (
                duration
                and duration > 0
                and duration % 1440 == 0
                and bare
                and re.search(r"天|周|星期", clean)
            ):
                row.update(time=day + " 00:00", minutes=duration)
            elif duration and not whole:
                row.update(calendar_day=day, minutes=duration)
            elif bare or whole:
                if whole:
                    row.update(time=day + " 00:00", minutes=1440)
                else:
                    row["calendar_day"] = day
            elif rows:
                for k in ("time", "minutes", "end_time", "calendar_day"):
                    if k in rows[-1]:
                        row[k] = rows[-1][k]
            else:
                return None
            rows.append(row)
    if len(rows) > 5:
        raise ToolInputError("本轮最多可分别核验 5 个实况范围，请分批查询。")
    return rows


def _known_windows(rows):
    return [r for r in rows if r.get("time") and not r.get("calendar_day")]


def calendar_question(rows, *, explain=False):
    pending = next(r for r in rows if r.get("calendar_day"))
    day = pending["calendar_day"]
    label = _scope(pending)
    known = []
    options = []
    for row in _known_windows(rows):
        args = resolve_windows([row])[0][1]
        a, b = map(parse_time, (args["start_time"], args["end_time"]))
        window = f"{a:%H:%M}–" + (f"{b:%m-%d} " if b.date() != a.date() else "") + f"{b:%H:%M}"
        known.append(f"{_scope(row)} {a:%Y-%m-%d} {window}")
        if a.date().isoformat() == day and not pending.get("minutes"):
            options.append(
                dict(
                    label="与" + _scope(row) + "相同",
                    detail=window,
                    value=f"{a:%Y-%m-%d %H:%M} 至 {b:%Y-%m-%d %H:%M}"
                    if not (a.second or b.second or a.microsecond or b.microsecond)
                    else f"{a.isoformat()} 至 {b.isoformat()}",
                )
            )
    if pending.get("end_time") and not pending.get("time"):
        stop = parse_time(pending["end_time"])
        question = (
            f"{label}的截止时间是 {stop:%Y-%m-%d %H:%M}。还缺开始时刻，{day} 从几点开始统计？"
        )
        if explain:
            question = f"缺的是{label}的开始时间。你给了开始日期 {day} 和截止时刻 {stop:%Y-%m-%d %H:%M}。请确认 {day} 从几点开始？"
        options = []
        for clock in dict.fromkeys(["00:00", stop.strftime("%H:%M")]):
            if parse_time(day + " " + clock) < stop:
                options.append(dict(label="从 " + clock + " 开始", detail=day, value=clock))
        hint = "只需填写开始时刻，例如零点、早上 6 点或 08:30"
    elif pending.get("time"):
        start = parse_time(pending["time"])
        question = f"{label}从 {start:%Y-%m-%d %H:%M} 开始，要统计多久？"
        if pending.get("end_day"):
            return dict(
                question=f"{label}从 {start:%Y-%m-%d %H:%M} 开始，到 {pending['end_day']} 几点结束？",
                detail="，".join(known),
                options=[],
                hint="输入截止时刻，例如早上6点",
            )
        options = [
            dict(
                label=f"{h} 小时",
                detail="截至 " + (start + timedelta(hours=h)).strftime("%m-%d %H:%M"),
                value=f"{h}小时",
            )
            for h in (1, 3)
        ]
        hint = "输入时长或截止时刻，例如 2 天、到次日早上 6 点"
    elif pending.get("minutes"):
        role = "截止" if pending["minutes"] < 0 else "开始"
        question = (
            f"{label}要统计 {day} 的{duration_label(abs(pending['minutes']))}，{role}时刻是几点？"
        )
        hint = "输入具体时刻，例如 18:15"
    else:
        question = f"{label}要统计 {day} 哪个时段的落雷？"
        options.insert(0, dict(label="统计全天", detail="00:00–次日 00:00 · 24 小时", value="全天"))
        hint = "输入其他时段，例如 08:00 至 12:00"
    return dict(
        question=question,
        detail=("已确定　" + "，".join(known)) if known else "",
        options=options,
        hint=hint,
    )


def requested_end_day(text, start):
    """A date alone cannot finalize the interval, but it can constrain the next reply."""
    m = re.fullmatch(rf"{END_PREFIX}\s*({REL_DAY}|{SHORT_DATE}|{DATE})[。！]?", text)
    if not m:
        return None
    value = m[1]
    if re.fullmatch(DATE, value):
        parse_time(value + " 00:00")
        return value
    return resolve_clock(value + " 00:00", start)[:10]


def complete_interval(text, start, *, reverse=False, correction=False, end_day=None):
    """A reply fills the missing endpoint. An explicit correction can replace an old end."""
    prefix = r"(?:从|自|开始时间[为是]?|起始时刻[为是]?)?" if reverse else END_PREFIX
    suffix = "开始|起" if reverse else "结束|为止|截止|就行|即可"
    match = re.fullmatch(rf"({prefix})\s*({BOUND_CLOCK})\s*(?:{suffix})?[。！!？?]?", text.strip())
    if match and (not correction or re.search("到|至|截止|结束", match[1])):
        reference = end_day + " 00:00" if end_day and re.fullmatch(CLOCK, match[2]) else start
        boundary = resolve_clock(match[2], reference)
        return boundary + " 至 " + start if reverse else start + " 至 " + boundary
    if (
        (
            re.match(r"^(?:请|就|一直|统计|查|改|延长)?(?:到|至|截至|截止|结束时间)", text)
            or (not correction and re.search(r"截止|截至|结束时间|结束日期|结束时刻", text))
        )
        and len(TIME.findall(text)) < 2
        and not SCOPE.search(text)
        and not NOT_OBSERVATION.search(text)
    ):
        raise ToolInputError("请明确结束时刻，例如到当天早上6点或到第二天早上6点。")
    if correction:
        return text
    if re.fullmatch(rf"(?:{REL_DAY}|{SHORT_DATE}|{DATE})[。！]?", text):
        raise ToolInputError(
            "请补充具体的开始时刻。" if reverse else "请补充具体的结束时刻，例如到第二天早上6点。"
        )
    if not TIME.search(text) and (pair := INTERVAL.fullmatch(text.strip("。 "))):
        if pair["last"]:
            return parse_time(start).date().isoformat() + " " + text.strip("。 ")
    return text


def _answer_day(text, old):
    """Resolve only the requested row. Re-validate every time before running any tool."""
    rows = [dict(r) for r in old]
    target = next(r for r in rows if r.get("calendar_day"))
    day = target["calendar_day"]
    if re.search(r"重新查询|另外查|换个问题|重新统计", text) or len(SCOPE.findall(text)) > 1:
        return None
    if named := LINE.search(text):
        if named[0].upper() != target.get("line_id"):
            return None
    if (
        "全域" in text
        and target.get("line_id")
        and not re.search("一样|相同|一致|同样|相同时间|同步", text)
    ):
        return None
    options = calendar_question(rows)["options"]
    index = re.fullmatch(r"(?:选|选择)?第?([12345一二三四五])(?:个|项|种)?[。！]?", text)
    if index:
        n = number(index[1])
        if n > len(options):
            return rows
        text = options[n - 1]["value"]
    if re.search(r"一样|相同|一致|同步|同一时段|同一时间|沿用|同上", text):
        same = [o for o in options if o["label"].startswith("与")]
        if len(same) != 1:
            return rows
        text = same[0]["value"]
    if target.get("end_time") and not target.get("time"):
        # An intent confirmation or a question about the prompt is not a clock.
        if re.search("还是|或者|哪个|哪一|为什么|是吗|吗|[?？]", text):
            return rows
        answer = LINE.sub(" ", text)
        clocks = list(re.finditer(BOUND_CLOCK, answer))
        if not 1 <= len(clocks) <= 2:
            return rows
        first = clocks[0]
        before = answer[: first.start()]
        after = answer[clocks[-1].end() :]
        # Extract the temporal values independently of conversational filler.
        # Do not reinterpret a cutoff, a choice or a competing duration as a start.
        if (
            re.search("截止|截至|结束|不[是要]|不要|不对|别用|[到至]\\s*$", before)
            or re.search("截止|结束|不对|不要", after)
            or re.search(rf"{DATE}|{SHORT_DATE}|{REL_DAY}", before + after)
            or DURATION.search(before + after)
        ):
            return rows
        start = resolve_clock(first[0], day + " 00:00")
        if len(clocks) == 2:
            if not RANGE.fullmatch(answer[first.end() : clocks[1].start()]):
                return rows
            target["end_time"] = resolve_clock(clocks[1][0], start)
        target.update(time=start)
        target.pop("calendar_day")
        resolve_windows([target])
        return rows
    if target.get("time"):
        if day_reply := requested_end_day(text, target["time"]):
            target["end_day"] = day_reply
            return rows
        text = normalize_ranges(
            complete_interval(text, target["time"], end_day=target.get("end_day"))
        )
        if (
            not TIME.search(text)
            and DURATION.search(text)
            and not re.search("这一天|一整天|全天", text)
        ):
            text = target["time"] + " 起" + text
    if (
        WHOLE_DAY.search(text) or text.strip("。！ ") in ("一天", "一整天", "整日")
    ) and not re.search(r"[:：]|[点时]\d|或|还是", text):
        selected = DAY_ONLY.search(text)
        target.update(time=(selected[0] if selected else day) + " 00:00", minutes=1440)
    else:
        if not TIME.search(text):
            text = DAY_ONLY.sub(" ", text)
            text = re.sub(
                r"(?<![\d:])" + CLOCK + BOUNDARY, lambda m: day + " " + m[0].zfill(5), text, count=1
            )
        dates = parse_times(text)
        if not dates:
            if DURATION.search(text):
                target["minutes"] = observation_span(text, anchored=True)
            return rows
        span = observation_span(LINE.sub(" ", TIME.sub(" ", text)), anchored=True)
        if len(dates) == 2:
            if span and parse_time(dates[1]) - parse_time(dates[0]) != timedelta(minutes=abs(span)):
                return rows
            target.pop("minutes", None)
            target.update(time=dates[0], end_time=dates[1])
        elif span or target.get("minutes"):
            target.update(time=dates[0], minutes=span or target["minutes"])
        else:
            parse_time(dates[0])
            target.update(time=dates[0], calendar_day=dates[0][:10])
            return rows
    target.pop("calendar_day")
    target.pop("end_day", None)
    if target.get("minutes") and re.search(r"均|都从|同时开始|同一时刻|一起开始", text):
        for row in rows:
            if (
                row.get("calendar_day") == day
                and row.get("minutes")
                and not row.get("time")
                and not LINE.search(text)
            ):
                row["time"] = target["time"]
                row.pop("calendar_day")
    resolve_windows([target])
    return rows


def extract_windows(text, previous):
    """Bind ordered scopes, intervals and durations. A single shared slot can be omitted on repeats."""
    if NOT_OBSERVATION.search(text) or re.search(r"未来|往后推|往前推|[上下]一帧", text):
        return None
    prior = previous.get("observation_windows") if previous.get("intent") == "lightning" else None
    if prior and any(row.get("calendar_day") for row in prior):
        answer = _answer_day(text, prior)
        if answer:
            return answer
        prior = None
    # A date supplied in a later turn completes only the date field.
    if (day_match := DAY_ONLY.fullmatch(text.strip("。 "))) and previous.get(
        "intent"
    ) == "lightning":
        day = day_match[0]
        parse_time(day + " 00:00")
        if prior and all(not row.get("time") for row in prior):
            return [dict(row, calendar_day=day) for row in prior]
        if not previous.get("time") and previous.get("pending_scope"):
            scope = previous["pending_scope"]
            rows = []
            if scope in ("area", "both"):
                rows.append({})
            if scope in ("line", "both"):
                rows.append(
                    {"line_id": previous.get("line_id"), "needs_line": not previous.get("line_id")}
                )
            for row in rows:
                if previous.get("observation_minutes"):
                    row.update(calendar_day=day, minutes=previous["observation_minutes"])
                else:
                    row.update(calendar_day=day)
            return rows
    if calendar := _day_rows(text, previous):
        return calendar
    if (
        prior
        and TIME.search(text)
        and re.search("实况|落雷|雷击|走廊", text)
        and not re.search("同样|相同|沿用|改到|换到", text)
    ):
        prior = None
    if prior and not re.search(r"往后|向后|前移|后移|倒退|回退|提前|推迟|延后|往前|向前", text):
        resumed = _resume(text, prior)
        if resumed:
            return resumed
    if (
        not re.search("实况|历史|落雷|雷击|正闪|负闪|观测|全域|走廊", text)
        and not prior
        and not (LINE.search(text) and DURATION.search(text))
    ):
        return None
    names = [(m.start(), None if m[0] == "全域" else m[0].upper()) for m in SCOPE.finditer(text)]
    if re.search(r"FDR|MOCK", LINE.sub(" ", text), re.I):
        return None
    # Keep shared-window and forecast plans on the existing single-query path.
    masked = LINE.sub(lambda m: "线" * len(m[0]), text)
    masked = (
        COMPACT_WINDOW.sub(r"\g<start>至\g<end>", masked)
        if len(TIME.findall(masked)) <= 1
        else masked
    )
    rest = INTERVAL.sub(lambda m: " " * len(m[0]), masked)
    count = len(list(DURATION.finditer(rest)))
    ranges = len(list(INTERVAL.finditer(masked)))
    lines = sum(name is not None for _, name in names)
    if (
        count < 2
        and ranges < 2
        and lines < 2
        and not (count and ranges and len(names) > 1 and RANGE.search(TIME.sub("", masked)))
    ):
        return None
    if re.search(r"或|还是|任选", text):
        raise ToolInputError("有多个备选条件，请确认要分别查询哪些范围和时段。")
    if not lines and (corridor := CORRIDOR.search(text)):
        names.append((corridor.start(), ""))
        names.sort()
    if len(names) < 2 and not re.search("分别|对比|比较|以及|并统计|再查|同时|、|和", text):
        return None
    parse_times(rest)
    anchors = _anchors(masked, previous.get("time"))
    spans = _spans(rest)
    if not names:
        names = [(0, previous.get("line_id"))]
    anchors = _group_values(masked, names, anchors)
    spans = _group_values(masked, names, spans)
    size = max(len(names), len(anchors), len(spans))
    if any(len(seq) not in (0, 1, size) for seq in (names, anchors, spans)):
        raise ToolInputError("范围与时段的数量无法对应，请补充每个范围的起止时间或时长。")
    if size > 5:
        raise ToolInputError("本轮最多可分别核验 5 个实况范围，请分批查询。")
    # A lone explicit interval and a separate duration belong to different scopes.
    # Separate start clocks do not share a duration unless the user says so.
    individual = (
        len(anchors) == size > 1
        and len(spans) == 1
        and not re.search("均|各自|各查|都是|都查|都统计|同样时长|相同时长", text)
    )
    mixed = len(spans) == 1 and any(len(pair) == 2 for _, pair in anchors) and size > 1
    if mixed and len(anchors) == 1:
        # A duration immediately qualifying an interval applies to the whole interval.
        expression = INTERVAL.search(masked)
        between = masked[expression.end() : spans[0][0]]
        if spans[0][0] >= expression.end() and re.fullmatch(
            r"[\s,，]*(?:共计|共|合计|时长|一共)?\s*", between
        ):
            mixed = False
    rows = []
    for i in range(size):
        line = names[i % len(names)][1]
        pair = anchors[i % len(anchors)][1] if anchors else [previous.get("time")]
        span = spans[i % len(spans)][1] if spans else None
        end = pair[1] if len(pair) == 2 else None
        if mixed:
            if len(anchors) == 1:
                if (i == 0) == (anchors[0][0] < spans[0][0]):
                    span = None
                else:
                    end = None
            elif end:
                span = None
        elif individual:
            owner = max((j for j, (pos, _) in enumerate(anchors) if pos < spans[0][0]), default=0)
            if i != owner:
                span = None
        row = {"time": pair[0], "line_id": line or None}
        if line == "":
            row["needs_line"] = True
        if end:
            if span and parse_time(end) - parse_time(pair[0]) != timedelta(minutes=abs(span)):
                raise ToolInputError("起止时间与所写时长不一致，请核实对应范围。")
            row["end_time"] = end
        elif span:
            row["minutes"] = span
        elif row["time"]:
            row["calendar_day"] = row["time"][:10]
        rows.append(row)
    return rows


def resolve_windows(rows):
    """Resolve each assignment independently and validate the full plan before dispatch."""
    steps = []
    for row in rows:
        anchor = parse_time(row["time"])
        minutes = row.get("minutes", 0)
        start = anchor + timedelta(minutes=min(minutes, 0))
        end = (
            parse_time(row["end_time"])
            if row.get("end_time")
            else anchor + timedelta(minutes=max(minutes, 0))
        )
        if end <= start:
            raise ToolInputError("结束时间必须晚于开始时间。如需跨日，请注明次日或完整日期。")
        args = dict(
            start_time=start.isoformat(), end_time=end.isoformat(), line_id=row.get("line_id")
        )
        steps.append(("query_lightning", args))
    return steps
