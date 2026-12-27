"""Historical lightning observation frames built from the local CSV source.

This adapter is deliberately separate from the probability-frame mock provider.
Signed current determines polarity. Forecasts remain separate from observations.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from agent.data_provider import DataError
from agent.data_provider import data_dir as configured_data_dir

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "model_training/csv_v2_sha256.json"
DATA_VERSION = "csv-v2-202606"
_load_lock = threading.Lock()
LOCAL = timezone(timedelta(hours=8))
STEP = timedelta(minutes=15)
ROWS = 65
COLS = 71
CELL_COUNT = ROWS * COLS


class ObservationDataError(RuntimeError):
    """The configured observation source is missing or malformed."""


def _source_dir(root: Path) -> Path:
    if root.resolve() == ROOT.resolve():
        try:
            return configured_data_dir()
        except DataError as exc:
            raise ObservationDataError(str(exc)) from None
    configured = os.getenv("LIGHTNING_DATA_DIR", "").strip()
    if configured:
        path = Path(configured)
        return path if path.is_absolute() else root / path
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
        [
            row.get("time", ""),
            row.get("cell_id", ""),
            row.get("current_ka", ""),
            row.get("stroke_type", ""),
            str(ordinal),
        ]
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


def _normalized_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for line in handle:
                digest.update(line.replace(b"\r\n", b"\n"))
    except OSError as exc:
        raise ObservationDataError(f"无法读取落雷观测源：{path.name}。") from exc
    return digest.hexdigest()


def _expected_sha256() -> str:
    try:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        expected = manifest[CsvObservationProvider.filename]
    except (OSError, ValueError, KeyError, TypeError):
        raise ObservationDataError(
            "落雷观测数据版本清单不可用，请检查 csv_v2_sha256.json。"
        ) from None
    if (
        not isinstance(expected, str)
        or len(expected) != 64
        or any(c not in "0123456789abcdef" for c in expected)
    ):
        raise ObservationDataError("落雷观测数据版本清单格式无效。")
    return expected


def _path_identity(path: Path) -> tuple[str, int, int, int]:
    stat = path.stat()
    return str(path.resolve()), stat.st_size, stat.st_mtime_ns, getattr(stat, "st_ino", 0)


def _source_signature(
    data_dir: Path,
) -> tuple[tuple[str, int, int, int], tuple[str, int, int, int]]:
    try:
        return _path_identity(data_dir / CsvObservationProvider.filename), _path_identity(MANIFEST)
    except OSError:
        raise ObservationDataError("数据不可用，请检查落雷 CSV 与版本清单是否存在。") from None


class CsvObservationProvider:
    """Load and aggregate the configured lightning CSV by 15-minute frame."""

    filename = "lightning_points_202606.csv"

    def __init__(
        self,
        root: Path = ROOT,
        data_dir: Path | None = None,
        expected_sha256: str | None = None,
    ):
        self.data_dir = Path(data_dir) if data_dir is not None else _source_dir(root)
        self.path = self.data_dir / self.filename
        if not self.path.is_file():
            raise ObservationDataError(
                f"未配置落雷观测源，请设置 LIGHTNING_DATA_DIR，缺少 {self.filename}。"
            )
        self._expected_sha256 = expected_sha256
        self._signature = _source_signature(self.data_dir) if expected_sha256 else None
        self.source_sha256: str | None = None
        self._frames: dict[datetime, list[dict[str, Any]]] = defaultdict(list)
        self._min_time: datetime | None = None
        self._max_time: datetime | None = None
        self._event_count = 0
        self.polarity_available = False
        self._load()
        if not self._frames:
            raise ObservationDataError("落雷观测源为空，无法建立历史事件链路。")

    def check_snapshot(self) -> None:
        """Check both files without scanning the monthly CSV on every tick."""
        if self._signature is not None and (
            self._signature != _source_signature(self.data_dir)
            or self.source_sha256 != _expected_sha256()
        ):
            raise ObservationDataError("观测源已变化，请清空当前观测并重新连接。")

    def _load(self) -> None:
        self.source_sha256 = _normalized_sha256(self.path)
        if self._expected_sha256 is not None and self.source_sha256 != self._expected_sha256:
            raise ObservationDataError("落雷观测数据版本校验失败，请检查本地 CSV 与版本清单。")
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
                    raise ObservationDataError(
                        f"落雷观测源第 {ordinal + 2} 行格点字段无效。"
                    ) from None
                in_grid = raw.get("in_grid") == "1"
                if cell_id != row * COLS + col or (
                    in_grid and (not 0 <= row < ROWS or not 0 <= col < COLS)
                ):
                    raise ObservationDataError(
                        f"落雷观测源第 {ordinal + 2} 行 cell_id 与行列不一致。"
                    )
                current_ka = _finite(raw.get("current_ka"))
                frame = _frame_start(event_time)
                event = {
                    "event_id": _event_id(raw, ordinal),
                    "event_time": _iso(event_time),
                    "row": row,
                    "col": col,
                    "cell_id": cell_id,
                    "current_ka": current_ka,
                    "stroke_type": raw.get("stroke_type") or None,
                    "in_grid": in_grid,
                }
                self._frames[frame].append(event)
                self._event_count += 1
                self.polarity_available = self.polarity_available or current_ka is not None
                self._min_time = (
                    event_time if self._min_time is None else min(self._min_time, event_time)
                )
                self._max_time = (
                    event_time if self._max_time is None else max(self._max_time, event_time)
                )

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
            "data_version": DATA_VERSION,
            "source_sha256": self.source_sha256,
            "event_count": self._event_count,
            "frame_count": self.frame_count,
            "start_time": _iso(self._min_time) if self._min_time else None,
            "end_time": _iso(self._max_time) if self._max_time else None,
            "start_day": self._min_time.date().isoformat() if self._min_time else None,
            "end_day": self._max_time.date().isoformat() if self._max_time else None,
            "resolution_km": 2,
            "polarity_available": self.polarity_available,
            "forecast_available": False,
            "line_identity_available": False,
            "notes": [
                "历史事件来自已校验的本机 CSV，不将其描述为在线实况。",
                "current_ka 正负号表示极性，正值计正闪，负值计负闪，零值只计总数。",
                "地图指标只计 in_grid=1 的落雷格点，包括入格次数、正负闪和入格最大绝对电流。",
                "全量事件及峰值另行保留，不能替代入格地图指标。",
                "没有授权线路身份时不将事件关联到真实线路。",
            ],
        }

    def validate_day(self, day: str) -> datetime:
        if not isinstance(day, str):
            raise ObservationDataError("日期格式无效，请使用 YYYY-MM-DD。")
        try:
            base = datetime.strptime(day, "%Y-%m-%d")
        except ValueError:
            raise ObservationDataError("日期格式无效，请使用 YYYY-MM-DD。") from None
        if base.strftime("%Y-%m-%d") != day:
            raise ObservationDataError("日期格式无效，请使用 YYYY-MM-DD。")
        if (
            self._min_time is None
            or self._max_time is None
            or not (self._min_time.date() <= base.date() <= self._max_time.date())
        ):
            raise ObservationDataError("所选日期超出历史观测数据范围。")
        return base.replace(tzinfo=LOCAL)

    def frame(self, frame_time: datetime) -> dict[str, Any]:
        start = _frame_start(frame_time)
        events = list(self._frames.get(start, ()))
        all_currents = [event["current_ka"] for event in events if event["current_ka"] is not None]
        in_grid_currents = [
            event["current_ka"]
            for event in events
            if event["in_grid"] and event["current_ka"] is not None
        ]
        in_grid_count = sum(event["in_grid"] for event in events)
        summary = {
            "event_count": len(events),
            "in_grid_count": in_grid_count,
            "out_of_grid_count": len(events) - in_grid_count,
            "positive_count": sum(
                event["in_grid"] and event["current_ka"] is not None and event["current_ka"] > 0
                for event in events
            ),
            "negative_count": sum(
                event["in_grid"] and event["current_ka"] is not None and event["current_ka"] < 0
                for event in events
            ),
            "zero_current_count": sum(
                event["in_grid"] and event["current_ka"] == 0 for event in events
            ),
            "all_positive_count": sum(
                event["current_ka"] is not None and event["current_ka"] > 0 for event in events
            ),
            "all_negative_count": sum(
                event["current_ka"] is not None and event["current_ka"] < 0 for event in events
            ),
            "all_zero_current_count": sum(event["current_ka"] == 0 for event in events),
            "max_abs_current_ka": max((abs(current) for current in in_grid_currents), default=None),
            "all_max_abs_current_ka": max((abs(current) for current in all_currents), default=None),
            "polarity_available": self.polarity_available,
        }
        return {
            "schema_version": "observation.frame.v2",
            "source": self.capabilities(),
            "frame_time": _iso(start),
            "window_start": _iso(start),
            "window_end": _iso(start + STEP),
            "events": events,
            "summary": summary,
            "forecast": None,
            "line_risks": [],
        }

    def day_frame(self, day: str, index: int) -> dict[str, Any]:
        if not 0 <= index < 96:
            raise ObservationDataError("历史观测帧序号应在 0 到 95 之间。")
        base = self.validate_day(day)
        return self.frame(base + index * STEP)


@lru_cache(maxsize=1)
def _cached_provider(
    data_dir: str,
    signature: tuple[tuple[str, int, int, int], tuple[str, int, int, int]],
    expected_sha256: str,
    current_sha256: str,
) -> CsvObservationProvider:
    if current_sha256 != expected_sha256:
        raise ObservationDataError("落雷观测数据版本校验失败，请检查本地 CSV 与版本清单。")
    provider = CsvObservationProvider(data_dir=Path(data_dir), expected_sha256=expected_sha256)
    if _source_signature(Path(data_dir)) != signature:
        raise ObservationDataError("数据文件在读取期间发生变化，请重新查询。")
    return provider


def observation_provider() -> CsvObservationProvider:
    # lru_cache alone can parse the entire month twice on simultaneous misses.
    with _load_lock:
        return _verified_provider()


def _verified_provider() -> CsvObservationProvider:
    try:
        directory = configured_data_dir()
    except DataError as exc:
        raise ObservationDataError(str(exc)) from None
    signature_before = _source_signature(directory)
    expected_sha256 = _expected_sha256()
    current_sha256 = _normalized_sha256(directory / CsvObservationProvider.filename)
    signature_after = _source_signature(directory)
    if signature_before != signature_after:
        raise ObservationDataError("数据文件在读取期间发生变化，请重新查询。")
    return _cached_provider(
        str(directory.resolve()), signature_after, expected_sha256, current_sha256
    )


def _clear_observation_cache() -> None:
    _cached_provider.cache_clear()


observation_provider.cache_clear = _clear_observation_cache  # type: ignore[attr-defined]
