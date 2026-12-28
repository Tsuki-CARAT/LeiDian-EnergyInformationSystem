"""Select the configured observation source without loading training code."""

import json
import math
import os
import re
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values
from jsonschema import Draft202012Validator, FormatChecker
from jsonschema.exceptions import SchemaError, ValidationError

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = "model_training/mock/probability_frame.mock.json"
SCHEMA = "model_training/schemas/probability_frame.schema.json"
TOWERS = "agent/demo_towers.json"
LOCAL = timezone(timedelta(hours=8))
STEP = timedelta(minutes=15)
COUNT = 96
MAX_CELL_ID = 4614
DAY = datetime(2026, 6, 1, tzinfo=LOCAL)
END = DAY + timedelta(days=1)
# The longest supported observation source is the complete June publication.
HISTORY_END = datetime(2026, 7, 1, tzinfo=LOCAL)
HISTORY_MINUTES = (HISTORY_END - DAY) // timedelta(minutes=1)
LIMIT = "纯模拟历史回放，落雷事件复用共享样例。2 km 格点仅供教学，不能定位单塔或用于生产。"
LOCAL_LIMIT = "本地历史观测，非实时监测。2 km 格点仅供教学，不能定位单塔或用于生产。"


class ToolInputError(ValueError):
    """A user-facing error with no internal details."""


class DataError(RuntimeError):
    """The requested data source is unavailable or failed verification."""


def data_source() -> str:
    """A process-level switch. A request cannot choose a local path or change modes."""
    mode = os.getenv("LIGHTNING_DATA_SOURCE", "mock").strip().lower()
    if mode not in {"mock", "local"}:
        raise DataError("LIGHTNING_DATA_SOURCE 配置错误，请选择 mock 或 local。")
    return mode


def data_dir() -> Path:
    location = os.getenv("LIGHTNING_DATA_DIR")
    if location is None:
        location = dotenv_values(ROOT / ".env").get("LIGHTNING_DATA_DIR")
    if not location or not location.strip():
        raise DataError("数据不可用，请配置本地 LIGHTNING_DATA_DIR。")
    return ROOT / location


def usage_note():
    return LIMIT if data_source() == "mock" else LOCAL_LIMIT


class InvalidEndOfDay(ToolInputError):
    def __init__(self, day: str):
        self.day = day
        super().__init__(
            f"你想统计到 {day} 当天结束，还是再往后？"
            f"当天结束可写“{day} 24:00”。超过 24 点请写出次日的日期和时刻。"
        )


def normalize_midnight(value: str) -> str:
    """Roll 24:00 forward in the stated zone, before converting to Beijing time."""
    if value[11:14] != "24:" or not re.match(r"^\d{4}-\d{2}-\d{2}[ T]", value):
        return value
    day = value[:10]
    try:
        tomorrow = datetime.fromisoformat(day).date() + timedelta(days=1)
    except (ValueError, OverflowError):
        raise ToolInputError(f"{day} 不是有效的日末日期，请核对年月日。") from None
    # Validate before parsing, including fractional seconds beyond Python's precision.
    if not re.fullmatch(r"24:00(?::00(?:\.0+)?)?(?:Z|[+-]\d\d:\d\d)?", value[11:]):
        raise InvalidEndOfDay(day)
    return tomorrow.isoformat() + value[10] + "00" + value[13:]


def parse_time(value: str) -> datetime:
    try:
        if not isinstance(value, str) or ":" not in value or len(value.strip()) < 16:
            raise ValueError()
        dt = datetime.fromisoformat(normalize_midnight(value.strip()).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=LOCAL)
        return dt.astimezone(LOCAL)
    except ToolInputError:
        raise
    except (ValueError, OverflowError):
        raise ToolInputError("时间格式无效，请提供日期和时分，例如 2026-06-01 08:00。") from None


def align(dt: datetime) -> datetime:
    return dt.replace(minute=dt.minute // 15 * 15, second=0, microsecond=0)


def index_at(dt: datetime) -> int:
    if not DAY <= dt < END:
        raise ToolInputError("时间越界，当前模拟数据仅覆盖北京时间 2026-06-01 全天。")
    return (dt - DAY) // STEP


def utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise DataError(f"数据不可用，请检查 {path.name}。") from None


class FrameProvider:
    """A fixed mock day generated lazily, never represented as measured observations."""

    start, end = DAY, END
    is_mock = True
    sources = (SAMPLE, TOWERS)

    def __init__(self, root: Path = ROOT):
        source = read_json(root / SAMPLE)
        schema = read_json(root / SCHEMA)
        towers = read_json(root / TOWERS)
        try:
            Draft202012Validator.check_schema(schema)
            Draft202012Validator(schema, format_checker=FormatChecker()).validate(source)
            dt = parse_time(source["frame_time"])
            if not source["is_mock"] or source["product"] != "1h_24" or align(dt) != dt:
                raise ValueError()
            self.original_index = index_at(dt)
            if source["grid"]["coordinate_origin"] != "bottom_left_zero_based":
                raise ValueError()
            for point in source["lightning_points"]:
                if point["cell_id"] != point["row"] * 71 + point["col"]:
                    raise ValueError()
                if not dt <= parse_time(point["event_time"]) < dt + STEP:
                    raise ValueError()
            if not all(math.isfinite(v) for row in source["probability_grid"] for v in row):
                raise ValueError()
            self.lines = {line["line_id"]: line for line in towers["lines"]}
            if not towers["is_mock"] or not self.lines or len(self.lines) != len(towers["lines"]):
                raise ValueError()
            for line in self.lines.values():
                if not line["cells"] or any(
                    type(c) is not int or not 0 <= c <= MAX_CELL_ID for c in line["cells"]
                ):
                    raise ValueError()
                if line["voltage_kv"] != 10 or not 0 <= line["historical_fault_count"]:
                    raise ValueError()
        except (ValidationError, SchemaError, KeyError, ValueError, TypeError, IndexError):
            raise DataError("数据不可用，模拟帧、时间、格点或线路配置不符合共享规范。") from None
        self._source = source
        self.product = source["product"]
        self.version = source["schema_version"]
        self.probs = tuple(v for row in source["probability_grid"] for v in row)

    def line(self, line_id: str):
        if line_id not in self.lines:
            raise ToolInputError("未知线路，请使用已注册的模拟线路，如 MOCK-LINE-001。")
        return self.lines[line_id]

    def points(self, index: int) -> list[dict]:
        if not 0 <= index < COUNT:
            raise ToolInputError("回放帧序号应在 0 到 95 之间。")
        shift = (index - self.original_index) * STEP
        return [
            dict(p, event_time=utc(parse_time(p["event_time"]) + shift))
            for p in self._source["lightning_points"]
        ]

    def frame(self, index: int) -> dict:
        points = self.points(index)
        result = deepcopy(self._source)
        result.update(frame_time=utc(DAY + index * STEP), lightning_points=points)
        return result

    def events(self, start: datetime, end: datetime):
        cur = align(start)
        while cur < end:
            for point in self.points(index_at(cur)):
                dt = parse_time(point["event_time"])
                if start <= dt < end:
                    yield dict(point, event_time=dt)
            cur += STEP


@lru_cache(maxsize=1)
def _mock() -> FrameProvider:
    return FrameProvider()


def provider() -> FrameProvider:
    """The legacy replay and demonstration report are mock-only."""
    if data_source() != "mock":
        raise DataError("本地模式下模拟报告和模拟回放不可用。")
    return _mock()


def observations():
    if data_source() == "mock":
        return _mock()
    from agent.local_observations import load_local

    return load_local(data_dir())
