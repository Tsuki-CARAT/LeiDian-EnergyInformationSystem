"""Historical lightning observation frames built from the local CSV source.

This adapter is deliberately separate from the probability-frame mock provider.
It carries measured event fields that exist in the CSV and leaves unavailable
forecast and polarity fields absent instead of inventing values.
"""

from __future__ import annotations

import csv
import hashlib
import math
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LOCAL = timezone(timedelta(hours=8))
STEP = timedelta(minutes=15)
ROWS = 65
COLS = 71
CELL_COUNT = ROWS * COLS


class ObservationDataError(RuntimeError):
    """The configured observation source is missing or malformed."""


def _source_dir(root: Path) -> Path:
    configured = os.getenv("LIGHTNING_DATA_DIR", "").strip()
    if configured:
        path = Path(configured)
        if not path.is_absolute():
            path = (root / path).resolve()
        return path
    return root / "02_原始数据"


def _parse_local_time(value: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).replace(tzinfo=LOCAL)
        except ValueError:
            continue
    raise ObservationDataError("落雷观测时间格式无效。")


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _frame_start(dt: datetime) -> datetime:
    dt = dt.astimezone(LOCAL)
    return dt.replace(minute=dt.minute // 15 * 15, second=0, microsecond=0)


def _event_id(row: dict[str, str], ordinal: int) -> str:
    raw = "|".join(
        [row.get("time", ""), row.get("cell_id", ""), row.get("current_ka", ""), row.get("stroke_type", ""), str(ordinal)]
    )
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _finite(value: str | None) -> float | None:
    if value is None or not value.strip():
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


class CsvObservationProvider:
    """Load and aggregate the configured lightning CSV by 15-minute frame."""

    filename = "lightning_points_202606.csv"

    def __init__(self, root: Path = ROOT, data_dir: Path | None = None):
        self.data_dir = data_dir or _source_dir(root)
        self.path = self.data_dir / self.filename
        if not self.path.is_file():
            raise ObservationDataError(
                f"未配置落雷观测源，请设置 LIGHTNING_DATA_DIR，缺少 {self.filename}。"
            )
        self._frames: dict[datetime, list[dict[str, Any]]] = defaultdict(list)
        self._min_time: datetime | None = None
        self._max_time: datetime | None = None
        self._load()
        if not self._frames:
            raise ObservationDataError("落雷观测源为空，无法建立历史事件链路。")

    def _load(self) -> None:
        try:
            handle = self.path.open("r", encoding="utf-8-sig", newline="")
        except OSError as exc:
            raise ObservationDataError(f"无法读取落雷观测源：{self.path.name}。") from exc
        with handle:
            reader = csv.DictReader(handle)
            required = {"time", "row", "col", "cell_id", "current_ka", "stroke_type", "in_grid"}
            if not required.issubset(set(reader.fieldnames or [])):
                raise ObservationDataError("落雷观测源缺少时间、格点、电流或回击类型字段。")
            for ordinal, raw in enumerate(reader):
                try:
                    event_time = _parse_local_time(raw["time"])
                    row = int(raw["row"])
                    col = int(raw["col"])
                    cell_id = int(raw["cell_id"])
                except (KeyError, TypeError, ValueError):
                    raise ObservationDataError(f"落雷观测源第 {ordinal + 2} 行格点字段无效。") from None
                in_grid = raw.get("in_grid") == "1"
                if cell_id != row * COLS + col or (in_grid and (not 0 <= row < ROWS or not 0 <= col < COLS)):
                    raise ObservationDataError(f"落雷观测源第 {ordinal + 2} 行 cell_id 与行列不一致。")
                frame = _frame_start(event_time)
                event = {
                    "event_id": _event_id(raw, ordinal),
                    "event_time": _iso(event_time),
                    "row": row,
                    "col": col,
                    "cell_id": cell_id,
                    "current_ka": _finite(raw.get("current_ka")),
                    "stroke_type": raw.get("stroke_type") or None,
                    "in_grid": in_grid,
                }
                self._frames[frame].append(event)
                self._min_time = event_time if self._min_time is None else min(self._min_time, event_time)
                self._max_time = event_time if self._max_time is None else max(self._max_time, event_time)

    @property
    def frame_count(self) -> int:
        if self._min_time is None or self._max_time is None:
            return 0
        return int((_frame_start(self._max_time) - _frame_start(self._min_time)) / STEP) + 1

    def capabilities(self) -> dict[str, Any]:
        return {
            "kind": "csv_historical_observation",
            "configured": True,
            "source_file": self.path.name,
            "source_directory": str(self.data_dir),
            "event_count": sum(len(events) for events in self._frames.values()),
            "frame_count": self.frame_count,
            "start_time": _iso(self._min_time) if self._min_time else None,
            "end_time": _iso(self._max_time) if self._max_time else None,
            "resolution_km": 2,
            "polarity_available": False,
            "forecast_available": False,
            "line_identity_available": False,
            "notes": [
                "历史事件来自本机 CSV，不将其描述为在线实况。",
                "current_ka 与 stroke_type 保留原字段，CSV 未提供正负极性。",
                "没有授权线路身份时不将事件关联到真实线路。",
            ],
        }

    def frame(self, frame_time: datetime) -> dict[str, Any]:
        start = _frame_start(frame_time)
        events = list(self._frames.get(start, ()))
        currents = [abs(event["current_ka"]) for event in events if event["current_ka"] is not None]
        return {
            "schema_version": "observation.frame.v1",
            "source": self.capabilities(),
            "frame_time": _iso(start),
            "window_start": _iso(start),
            "window_end": _iso(start + STEP),
            "events": events,
            "summary": {
                "event_count": len(events),
                "in_grid_count": sum(event["in_grid"] for event in events),
                "max_abs_current_ka": max(currents) if currents else None,
                "positive_count": None,
                "negative_count": None,
                "polarity_available": False,
            },
            "forecast": None,
            "line_risks": [],
        }

    def day_frame(self, day: str, index: int) -> dict[str, Any]:
        try:
            base = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=LOCAL)
        except ValueError:
            raise ObservationDataError("日期格式无效，请使用 YYYY-MM-DD。") from None
        if not 0 <= index < 96:
            raise ObservationDataError("历史观测帧序号应在 0 到 95 之间。")
        return self.frame(base + index * STEP)


@lru_cache(maxsize=1)
def observation_provider() -> CsvObservationProvider:
    return CsvObservationProvider()
