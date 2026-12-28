"""Separate relative observation windows from prediction leads and replay shifts."""

import re
from decimal import Decimal

from agent.data_provider import HISTORY_MINUTES, ToolInputError
from agent.forecast import HORIZON, PRODUCT

DURATION = re.compile(
    r"(?P<before>过去|此前|之前|最近|近|前|回看|回溯|往回|向前)?\s*"
    r"(?P<n>[+-]?\d+(?:[.．]\d+)?|[零一二两三四五六七八九十百]+|半)"
    r"\s*个?\s*(?P<half>半)?\s*(?:(?P<unit>小时|钟头|分钟|h(?![a-z0-9_])|min(?![a-z]))"
    r"|(?P<days>天|日内|周|星期)(?:(?P<day_half>半)|(?:零|又)?\s*(?P<hours>\d{1,2}|[一二两三四五六七八九十]+)\s*个?小时)?)"
    r"(?:\s*(?P<extra>\d{1,2})\s*分钟)?",
    re.I,
)


def number(word):
    if word.isdigit():
        return int(word)
    digits = "零一二三四五六七八九"
    word = word.replace("两", "二")
    if word in digits and len(word) == 1:
        return digits.index(word)
    if word.count("十") == 1:
        left, right = word.split("十")
        if len(left) <= 1 and len(right) <= 1:
            return (digits.index(left) if left else 1) * 10 + (digits.index(right) if right else 0)
    raise ValueError


def observation_span(text, *, anchored=False):
    """Signed minutes. Negative spans end at the anchor, positive spans start there."""
    text = HORIZON.sub("，", PRODUCT.sub("，", text))
    # With an explicit clock, “往后三小时” is a window, not a replay shift.
    if anchored:
        text = re.sub(r"(?:往|向)前(?:看|查)?", "前", text)
        text = re.sub(r"(?:往|向)后(?:看|查)?", "起", text)
    else:
        text = re.sub(
            r"(?:往后|向后|后移|推后|推迟|延后|往前|向前|前移|提前|倒退|回退)(?:再)?(?:推|移|调|挪|看)?(?:动)?\s*(?:半|[一二两三四五六七八九十]+|\d+)\s*(?:个?小时|分钟|帧|刻钟|天|周)",
            "，",
            text,
        )
    if re.search(r"(?:\d+|[一二两三四五六七八九十]+|半)\s*(?:秒钟?|刻钟)", text):
        raise ToolInputError("请使用天、小时、分钟或完整起止时间。")
    matches = list(DURATION.finditer(text))
    if matches and re.search(r"超过|大于|小于|不少于|不到|至少|至多|不确定", text):
        raise ToolInputError("请给出确定的统计时长或完整起止时间。")
    if not matches:
        if re.search(r"小时|分钟|钟头", text):
            raise ToolInputError("请明确实况时长，例如起两小时或过去 90 分钟。")
        return None
    if len(matches) > 1:
        raise ToolInputError("识别到多个时长，请说明各自对应的范围，或注明要分别查询这些时段。")
    m = matches[0]
    if re.search(r"小时|分钟|钟头", text[: m.start()] + text[m.end() :]) or re.match(
        r"\s*半", text[m.end() :]
    ):
        raise ToolInputError("请明确一个查询时长，例如 90 分钟。")
    if re.search(r"(?:\d|[一二两三四五六七八九十])\s*[到至~～—–.点或、-]\s*$", text[: m.start()]):
        raise ToolInputError("无法确定唯一的查询时长，请给出完整起止时间。")
    try:
        n = m["n"].replace("．", ".")
        value = (
            Decimal("0.5")
            if n == "半"
            else Decimal(n)
            if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", n)
            else number(n)
        )
        if m["days"]:
            unit = 7 * 1440 if m["days"] in ("周", "星期") else 1440
            total = value * unit + (unit // 2 if m["day_half"] or m["half"] else 0)
            total += number(m["hours"] or "0") * 60 + int(m["extra"] or 0)
        else:
            hours = m["unit"].lower() in ("小时", "钟头", "h")
            if not hours and (m["half"] or m["extra"]):
                raise ValueError
            total = value * (60 if hours else 1) + (30 if m["half"] else 0) + int(m["extra"] or 0)
        if value <= 0 or total != int(total) or not 1 <= total <= HISTORY_MINUTES:
            raise ValueError
    except (ValueError, OverflowError):
        raise ToolInputError("统计时长须为正整数分钟，且不能超出可用历史数据范围。") from None
    return int(total) * (-1 if m["before"] else 1)


def duration_label(minutes):
    hours, rest = divmod(minutes, 60)
    return (f"{hours}小时" if hours else "") + (f"{rest}分钟" if rest else "")
