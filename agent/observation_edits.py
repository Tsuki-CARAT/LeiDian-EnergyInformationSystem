"""Bind a follow-up boundary to the actual observation(s) from the last answer."""

import re

from agent.data_provider import DAY, HISTORY_END, ToolInputError, parse_time
from agent.durations import DURATION, number
from agent.observation_requests import (
    BOUND_CLOCK,
    CLOCK,
    CORRIDOR,
    DATE,
    LINE,
    NOT_OBSERVATION,
    REL_DAY,
    SCOPE,
    SHORT_DATE,
    requested_end_day,
    resolve_clock,
    resolve_windows,
)

CHANGE = re.compile(
    r"修改|调整|改为|改成|改到|改至|改一下|延长|延至|延续|缩短|变更|换成|上面|上述|上次|上轮|上一|刚才|之前的|保持|不变"
)
START = re.compile(r"开始时间|开始时刻|起始|起点|起算|开头")
STOP = re.compile(r"截止|截至|结束|终点|终止|最后时刻|统计到|查到|算到|延长|缩短")
VALUE = re.compile(rf"{BOUND_CLOCK}|{DATE}|{SHORT_DATE}|(?:{REL_DAY})(?![天小时])")
ONLY = re.compile(r"只(?:查|看|统计|保留|要|重新查)|仅(?:查|看|统计|保留)|单独(?:查|统计|看)")


def is_revision(text, previous):
    if previous.get("intent") != "lightning" or previous.get("pending_scope"):
        return False
    if NOT_OBSERVATION.search(text) or re.search(r"未来|上一帧|下一帧|往前推|往后推", text):
        return False
    if re.search(r"重新查询|另查|换个问题|重新统计", text):
        return False
    if previous.get("pending_edit"):
        return not (re.search("查询|统计", text) and len(VALUE.findall(text)) >= 2)
    if not (
        previous.get("observation_windows")
        or previous.get("start_time")
        and previous.get("end_time")
    ):
        return False
    if CHANGE.search(text) or re.search(r"统计到|查到|算到|落雷到|落雷至", text):
        return True
    return bool(
        not re.match(r"^(?:请|帮我)?(?:查询|统计|查)[^到至]", text)
        and (STOP.search(text) or re.search(r"到|至", text))
    )


def _completed(previous):
    rows = previous.get("observation_windows")
    if not rows:
        if not previous.get("start_time") or not previous.get("end_time"):
            return []
        lines = [previous.get("line_id")]
        if previous.get("both_scopes") and lines[0]:
            lines.insert(0, None)
        return [
            dict(line_id=line, time=previous["start_time"], end_time=previous["end_time"])
            for line in lines
        ]
    if any(row.get("calendar_day") or row.get("needs_line") or not row.get("time") for row in rows):
        return []
    # A negative duration stores the old end as its anchor. Resolve it before editing.
    return [
        dict(line_id=a["line_id"], time=a["start_time"], end_time=a["end_time"])
        for _, a in resolve_windows(rows)
    ]


def _targets(text, rows):
    # “全域不变，只改 FDR-01” names both scopes but only edits one.
    clean = re.sub(
        rf"(?:保持)?(?:{SCOPE.pattern})\s*(?:走廊|线路)?(?:的)?(?:时间|时段|统计)?(?:保持)?不变",
        "",
        text,
        flags=re.I,
    )
    names = {m[0].upper() for m in SCOPE.finditer(clean)}
    if re.search("FDR|MOCK", LINE.sub("", clean), re.I):
        raise ToolInputError("请确认要修改的完整线路编号。")
    labels = [r.get("line_id") or "全域" for r in rows]
    if names:
        return [i for i, n in enumerate(labels) if n in names] if names.issubset(labels) else []
    if CORRIDOR.search(clean):
        return [i for i, r in enumerate(rows) if r.get("line_id")]
    return list(range(len(rows)))


def _field(before, after):
    labels = [
        (m.start(), field)
        for field, rule in (("start", START), ("end", STOP))
        for m in rule.finditer(before)
    ]
    if re.search(r"从\s*$", before) or re.match(r"\s*(?:开始|起算)", after):
        return "start"
    if labels:
        return max(labels)[1]
    if re.search(r"[到至]\s*$", before) or re.match(r"\s*(?:结束|截止|为止)", after):
        return "end"
    return None


def revise_windows(text, previous):
    """Return updated rows and an optional pending choice, or None for a different task."""
    if not is_revision(text, previous) or not (rows := _completed(previous)):
        return None
    edit = previous.get("pending_edit")
    values = list(VALUE.finditer(text))
    if len(values) > 1:
        # Leave complete replacement intervals to the ordinary range parser.
        if len(values) == 2 and re.fullmatch(
            r"\s*(?:至|到|~|～|—|–|-)\s*", text[values[0].end() : values[1].start()]
        ):
            return None
        if (CHANGE.search(text) or STOP.search(text)) and not re.search("分别|并统计", text):
            raise ToolInputError("识别到多个时间，请说明哪个范围的开始或截止时刻需要改动。")
        return None
    if edit and edit.get("index") is not None and len(values) <= 1 and not SCOPE.search(text):
        i = edit["index"]
        if i >= len(rows) or not re.fullmatch(CLOCK, edit["value"]):
            raise ToolInputError("上次的统计范围已变化，请重新指定要调整的范围。")
        if not values:
            parse_time(resolve_clock(edit["value"], rows[i]["time"]))
            return rows, edit
        supplied = values[0][0]
        if not re.fullmatch(BOUND_CLOCK, supplied):
            day = requested_end_day(supplied, rows[i]["time"])
            supplied = resolve_clock(edit["value"], day + " 00:00")
        edit = dict(edit, value=supplied)
        targets = [i]
    elif values:
        m = values[0]
        before, after = text[: m.start()], text[m.end() :]
        field = _field(before, after)
        if not field:
            return None
        if DURATION.search(before + after) or re.search(r"或者|还是|不要改|不改|不是|取消", text):
            raise ToolInputError("请明确要修改的时刻和范围，已保留上次的查询条件。")
        value = m[0]
        if re.fullmatch(CLOCK, value):
            hour, rest = value.split(":", 1)
            value = hour.zfill(2) + ":" + rest
            parse_time(resolve_clock(value, rows[0]["time"]))
        edit = dict(field=field, value=value, only=bool(ONLY.search(text)))
        targets = _targets(text, rows)
    elif not edit:
        if CHANGE.search(text) and STOP.search(text) and not DURATION.search(text):
            targets = _targets(text, rows)
            if len(targets) == 1:
                row = rows[targets[0]]
                row.update(calendar_day=row["time"][:10])
                row.pop("end_time")
                return rows, None
            raise ToolInputError("要修改哪个范围的截止时刻？请说明范围和新的截止时间。")
        return None
    else:
        if (
            not SCOPE.search(text)
            and not CORRIDOR.search(text)
            and not re.search(r"第|选|全部|一起|都|^\d+$", text)
        ):
            return rows, edit
        targets = _targets(text, rows)
    choice = re.fullmatch(r"(?:选|选择)?第?([12345一二三四五])(?:个|项|条)?[。！]?", text)
    if choice and previous.get("pending_edit"):
        i = number(choice[1]) - 1
        targets = [i] if i < len(rows) else []
    if not targets:
        return rows, edit
    anchors = {rows[i]["time" if edit["field"] == "end" else "end_time"] for i in targets}
    if (
        len(targets) > 1
        and not re.search(r"均|全部|一起|同时改|都改|都到|一并", text)
        and (len(anchors) > 1 or len({rows[i].get("line_id") for i in targets}) < len(targets))
    ):
        return rows, edit

    value = edit["value"]
    if not VALUE.fullmatch(value):
        raise ToolInputError("请重新说明需要修改的日期和时刻。")
    for i in targets:
        row = rows[i]
        label = row.get("line_id") or "全域"
        if not re.fullmatch(BOUND_CLOCK, value):
            if edit["field"] == "end":
                row.update(
                    calendar_day=row["time"][:10], end_day=requested_end_day(value, row["time"])
                )
                row.pop("end_time")
            else:
                row.update(calendar_day=requested_end_day(value, row["time"]))
                row.pop("time")
            continue
        # A clock alone on a multi-day correction does not identify an end date.
        if (
            edit["field"] == "end"
            and re.fullmatch(CLOCK, value)
            and row["time"][:10] != row["end_time"][:10]
        ):
            if len(targets) == 1:
                return rows, dict(edit, index=i)
            raise ToolInputError(f"原时段跨日，请说明要改到哪一天的 {value}。")
        key = "end_time" if edit["field"] == "end" else "time"
        row[key] = resolve_clock(value, row["time"])
        a, b = parse_time(row["time"]), parse_time(row["end_time"])
        if a < DAY or b > HISTORY_END:
            raise ToolInputError(
                f"{label} 修改后的时段越界。请在 {DAY:%Y-%m-%d %H:%M} 至 {HISTORY_END:%Y-%m-%d %H:%M} 之间选择时间。"
            )
        if a >= b:
            raise ToolInputError(
                f"{label} 的开始时刻 {a:%Y-%m-%d %H:%M} 必须早于截止时刻 {b:%Y-%m-%d %H:%M}，请核对要修改的日期和时间。"
            )
    return ([rows[i] for i in targets] if edit.get("only") else rows), None
