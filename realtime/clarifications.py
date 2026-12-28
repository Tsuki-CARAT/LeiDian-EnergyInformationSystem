"""Short-lived, single-use confirmations for local chat. Free text remains supported."""

from collections import OrderedDict
from copy import deepcopy
from threading import Lock
from time import monotonic
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from agent.conversation import scope
from agent.data_provider import ToolInputError, align, parse_time
from agent.forecast import Selection
from agent.planner import TIME


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    prompt_id: str = Field(pattern="^[a-f0-9]{32}$")
    line_id: str | None = Field(None, pattern=r"^FDR-[A-Z0-9_-]{1,90}$")
    time: str | None = Field(None, max_length=50)
    forecast: Selection | None = None


_pending = OrderedDict()
_lock = Lock()


def offer(reply):
    form = reply.get("clarification")
    if not form or form["kind"] != "slots":
        return
    now = monotonic()
    token = uuid4().hex
    form.update(prompt_id=token, expires_in_seconds=900)
    with _lock:
        while _pending and (len(_pending) >= 256 or next(iter(_pending.values()))[0] <= now):
            _pending.popitem(last=False)
        _pending[token] = (now + 900, scope(), deepcopy(form), deepcopy(reply["context"]))


def confirm(body):
    """Resolve validated choices into a canonical utterance for the same graph."""
    with _lock:
        entry = _pending.get(body.prompt_id)
    if not entry or entry[0] < monotonic() or scope() != entry[1]:
        raise ToolInputError("追问已提交或已过期，请重新提问。")
    _, _, form, context = entry
    values = body.model_dump(exclude_none=True, exclude={"prompt_id"})
    if set(values) != set(form["missing"]):
        raise ToolInputError("请仅补充提示框要求的全部条件。")
    parts = []
    if body.line_id:
        if body.line_id not in form["line_ids"]:
            raise ToolInputError("请在本次可选线路中选择。")
        parts.append(body.line_id)
    if body.time:
        if not TIME.fullmatch(body.time) or not body.time.isascii():
            raise ToolInputError("请提供完整日期和时间。")
        dt = parse_time(body.time)
        if dt != align(dt):
            raise ToolInputError("请选择整刻钟起报时间。")
        if window := form.get("observation_range"):
            if not parse_time(window["start"]) <= dt < parse_time(window["end_exclusive"]):
                raise ToolInputError("所选实况时段越界，请在可用观测范围内选择。")
        parts.append(dt.isoformat())
    if "forecast_ranges" in form:
        selected = body.forecast.model_dump() if body.forecast else context
        dt = align(parse_time(body.time or context.get("time")))
        if not any(
            r["product"] == selected.get("product")
            and r["head"] == selected.get("head")
            and parse_time(r["start"]) <= dt < parse_time(r["end_exclusive"])
            for r in form["forecast_ranges"]
        ):
            raise ToolInputError("该时间、产品和预测头组合不可用，请重新选择。")
    if body.forecast:
        parts.append(f"{body.forecast.product} 第 {body.forecast.head} 头")
    with _lock:
        if not _pending.pop(body.prompt_id, None):
            raise ToolInputError("本次追问已经提交，请勿重复确认。")
    return " ".join(parts), context
