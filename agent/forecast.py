"""Parse forecast selections and derive Beijing validity from the issue frame."""

import re
from datetime import timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agent.data_provider import ToolInputError, align, parse_time

Product = Literal["1h_24", "3h_8", "1h_3h"]
HEAD_COUNTS = {"1h_24": 24, "3h_8": 8, "1h_3h": 2}
PRODUCT = re.compile(r"(?<![\w.])(?:1h[_×x*]24|3h[_×x*]8|1h[_&+]3h)(?![\w.])|双头", re.I | re.ASCII)
HEAD = re.compile(
    r"(?:预测头|head)\s*[=:：#]?\s*(\d+)(?![a-z0-9_.+-])|第\s*(\d+)\s*(?:个?预测头|头)", re.I
)
HORIZON = re.compile(r"未来\s*(\d+|一|三)\s*(?:小时|h)(?![a-z0-9_.])", re.I)


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    product: Product
    head: int = Field(ge=1, le=24)


def validity(time: str, product: Product, head: int) -> dict:
    if type(head) is not int or not 1 <= head <= HEAD_COUNTS[product]:
        raise ToolInputError(f"{product} 的预测头须为 1 至 {HEAD_COUNTS[product]} 的整数。")
    dt = align(parse_time(time))
    if product == "1h_3h":
        start, end = 0, (1, 3)[head - 1]
    else:
        width = 3 if product == "3h_8" else 1
        start, end = (head - 1) * width, head * width
    try:
        return dict(
            valid_start=(dt + timedelta(hours=start)).isoformat(),
            valid_end=(dt + timedelta(hours=end)).isoformat(),
        )
    except OverflowError:
        raise ToolInputError("预测时间越界，请核对起报时刻。") from None


def selection(text: str, previous: dict) -> dict:
    """Never inherit a head across products or trust client-supplied validity."""
    products = {
        re.sub("[×x*&+]", "_", s.lower()).replace("双头", "1h_3h") for s in PRODUCT.findall(text)
    }
    rest = PRODUCT.sub("，", text)
    if re.search(
        r"\d+\s*h\s*[_×x*&+]|产品\s*(?:为|是|[=:：])?\s*(?!head|\d{4}-)[a-z0-9]", rest, re.I
    ):
        raise ToolInputError("无法识别产品，请选择 1h_24、3h_8 或双头产品。")
    if "未来" in HORIZON.sub("", text):
        raise ToolInputError("请说明完整的预测窗口，例如双头产品未来 3 小时。")
    heads = {int(a or b) for a, b in HEAD.findall(text)}
    if re.search(r"预测头|head|第\s*[^，。！？\s]+\s*头", HEAD.sub("", text), re.I):
        raise ToolInputError("请提供完整的整数预测头编号。")
    hours = {int({"一": "1", "三": "3"}.get(n, n)) for n in HORIZON.findall(text)}
    if max(map(len, (products, heads, hours))) > 1:
        raise ToolInputError("一次请选择一种产品和一个预测窗口。")
    old = previous.get("product")
    product = next(iter(products), old)
    head = next(iter(heads), None)
    if hours:
        duration = hours.pop()
        if not product:
            product = "1h_3h"
        expected = {"1h_3h": {1: 1, 3: 2}, "1h_24": {1: 1}, "3h_8": {3: 1}}[product].get(duration)
        if not expected or head not in (None, expected):
            raise ToolInputError("预测头与累计时长不匹配，请核对产品及有效窗口。")
        head = expected
    # A head supplied before its product is pending, not evidence from a prior field.
    if head is None and (old is None or product == old):
        head = previous.get("head")
    if head is not None and not 1 <= head <= max(HEAD_COUNTS.values()):
        raise ToolInputError("预测头超出范围，请核对产品与预测头编号。")
    if not product and head is None:
        return {}
    return dict(product=product, head=head)


def forecast_args(context: dict) -> dict:
    """Only a complete selection can opt into the dedicated synthetic fixture."""
    if context.get("head") is None:
        return {}
    product, head = context["product"], context["head"]
    context.update(validity(context["time"], product, head))
    return {"forecast": {"product": product, "head": head}}
