"""Independent Kafka-to-JSON/SSE gateway for the validated step-6 stream.

The gateway never changes the existing dashboard or API. It consumes Kafka through
this project's console tools so the base environment needs no new Kafka package.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import subprocess
import threading
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Protocol

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
GRID_ROWS, GRID_COLS, CELLS, WINDOWS = 65, 71, 4615, 96
DATA_VERSION = "csv-v2-202606"
LOCAL_SOURCE_SHA = "f30fc2737ed2c76e0e7600b1fc3cd17d0b34528b9a92abdbcbeab63b9f36cee6"
START = datetime.fromisoformat("2026-06-15T00:00:00+08:00")
STEP_SECONDS = 900


class GatewayError(RuntimeError):
    pass


class TopicReader(Protocol):
    def read(self, topic: str) -> tuple[int, list[dict[str, Any]]]: ...


@dataclass
class GatewayConfig:
    window_topic: str
    prediction_topic: str = "risk-predictions"
    events_topic: str | None = None
    bootstrap: str = "kafka:9092"
    container: str = "lightning-kafka"
    verify_local_prediction: bool = True
    source_sha256: str = LOCAL_SOURCE_SHA
    data_version: str = DATA_VERSION
    poll_seconds: float = 2.0
    window_start: datetime = START


@dataclass
class ConsoleTopicReader:
    container: str = "lightning-kafka"
    bootstrap: str = "kafka:9092"
    docker_binary: str = "docker"
    _cache: dict[str, tuple[int, list[dict[str, Any]]]] = field(default_factory=dict)

    def _run(self, *args: str, timeout: int = 90) -> str:
        result = subprocess.run(
            [self.docker_binary, "exec", self.container, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )
        if result.returncode:
            raise GatewayError(f"Kafka command failed: {result.stderr[-1000:]}")
        return result.stdout

    def _offset(self, topic: str, when: str) -> int:
        raw = self._run(
            "/opt/kafka/bin/kafka-get-offsets.sh",
            "--bootstrap-server",
            "localhost:9092",
            "--topic",
            topic,
            "--time",
            when,
        )
        entries = [line.rsplit(":", 2) for line in raw.splitlines() if line.startswith(topic + ":")]
        if len(entries) != 1 or entries[0][1] != "0":
            raise GatewayError(f"Gateway requires one Kafka partition for {topic}")
        return int(entries[0][2])

    def read(self, topic: str) -> tuple[int, list[dict[str, Any]]]:
        earliest = self._offset(topic, "earliest")
        latest = self._offset(topic, "latest")
        if earliest != 0:
            raise GatewayError(
                f"Topic {topic} starts at offset {earliest}. Complete evidence is unavailable"
            )
        if latest == 0:
            return 0, []
        cached = self._cache.get(topic)
        if cached is not None and cached[0] == latest:
            return cached
        raw = self._run(
            "/opt/kafka/bin/kafka-console-consumer.sh",
            "--bootstrap-server",
            "localhost:9092",
            "--topic",
            topic,
            "--partition",
            "0",
            "--offset",
            "0",
            "--max-messages",
            str(latest),
            "--timeout-ms",
            "15000",
            "--property",
            "print.key=true",
            "--property",
            "key.separator=|",
        )
        rows: list[dict[str, Any]] = []
        for line in raw.splitlines():
            if "|" not in line:
                continue
            key, value = line.split("|", 1)
            try:
                item = json.loads(value)
            except json.JSONDecodeError as exc:
                raise GatewayError(f"Invalid JSON in {topic}: {exc}") from exc
            if item.get("key") is not None and item.get("key") != key:
                raise GatewayError(f"Kafka key differs from payload key in {topic}")
            item["_kafka_key"] = key
            rows.append(item)
        if len(rows) != latest:
            raise GatewayError(f"Incomplete Kafka read for {topic}: {len(rows)} != {latest}")
        result = (latest, rows)
        self._cache[topic] = result
        return result


@dataclass
class FixtureTopicReader:
    topics: dict[str, Path]

    def read(self, topic: str) -> tuple[int, list[dict[str, Any]]]:
        path = self.topics.get(topic)
        if path is None or not path.is_file():
            raise GatewayError(f"Fixture topic is unavailable: {topic}")
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
        return len(rows), rows


def _stable_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = row.get("key") or row.get("_kafka_key")
        if not isinstance(key, str) or not key:
            raise GatewayError("Output record has no stable key")
        previous = result.get(key)
        if previous is not None and previous != row:
            raise GatewayError(f"Conflicting records for stable key {key}")
        result[key] = row
    return list(result.values())


def _latest_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep the last Kafka revision for each prediction key."""
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        key = row.get("key") or row.get("_kafka_key")
        if not isinstance(key, str) or not key:
            raise GatewayError("Prediction record has no Kafka key")
        result[key] = row
    return list(result.values())


def _iso_seconds(value: str) -> str:
    return datetime.fromisoformat(value).isoformat(timespec="seconds")


def assemble_observation_frames(rows: Iterable[dict[str, Any]], config: GatewayConfig) -> list[dict[str, Any]]:
    """Convert the verified Kafka event topic to Atlas observation.frame.v2 payloads."""
    records = list(rows)
    begins = [row for row in records if row.get("record_type") == "BEGIN"]
    ends = [row for row in records if row.get("record_type") == "END"]
    if len(begins) != 1 or len(ends) != 1:
        raise GatewayError("Events topic must contain one BEGIN and one END record")
    begin, end = begins[0], ends[0]
    run_id = begin.get("run_id")
    if not isinstance(run_id, str) or end.get("run_id") != run_id:
        raise GatewayError("Events topic run_id mismatch")
    if begin.get("source_sha256") != config.source_sha256 or begin.get("data_version") != config.data_version:
        raise GatewayError("Events topic source identity mismatch")
    unique: dict[str, dict[str, Any]] = {}
    late = 0
    for row in records:
        if row.get("record_type") in {"BEGIN", "END", "BARRIER"}:
            continue
        event_id = row.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            raise GatewayError("Event record has no stable event_id")
        if row.get("run_id") != run_id or row.get("source_sha256") != config.source_sha256 or row.get("data_version") != config.data_version:
            raise GatewayError("Event source or run mismatch")
        # Keep the first business event. The step6 late test copy has its own ID.
        if row.get("fault_injection") == "explicit-copy-with-new-test-id-for-closed-window":
            late += 1
            continue
        unique.setdefault(event_id, row)
    if late != end.get("expected_late", 0):
        raise GatewayError("Unrecognized late events")
    expected_unique = int(end.get("expected_unique", len(unique)))
    if len(unique) + late != expected_unique:
        raise GatewayError(f"Event unique count mismatch: {len(unique)} != {expected_unique}")
    accepted = [
        row for row in unique.values() if row.get("in_grid") is True
    ]
    expected_accepted = int(end.get("expected_accepted", len(accepted)))
    if len(accepted) != expected_accepted:
        raise GatewayError(f"Event accepted count mismatch: {len(accepted)} != {expected_accepted}")
    expected_outside = int(end.get("expected_outside", 0))
    base = datetime.fromisoformat(str(begin["event_time"]).replace("Z", "+00:00"))
    if base.tzinfo is None:
        raise GatewayError("BEGIN event_time must include timezone")
    frames: list[dict[str, Any]] = []
    grouped: list[list[dict[str, Any]]] = [[] for _ in range(WINDOWS)]
    outside: list[int] = [0] * WINDOWS
    for row in unique.values():
        value = row.get("event_time")
        try:
            stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise GatewayError(f"Invalid event_time in events topic: {value}") from exc
        if stamp.tzinfo is None:
            raise GatewayError("Event event_time must include timezone")
        index = int((stamp - base).total_seconds() // STEP_SECONDS)
        if not 0 <= index < WINDOWS:
            continue
        if row.get("in_grid") is True:
            grouped[index].append(row)
        else:
            outside[index] += 1
    if sum(outside) != expected_outside:
        raise GatewayError(f"Event outside count mismatch: {sum(outside)} != {expected_outside}")
    for index in range(WINDOWS):
        start = base + (index * STEP_SECONDS) * __import__("datetime").timedelta(seconds=1)
        end_time = start + __import__("datetime").timedelta(seconds=STEP_SECONDS)
        events = []
        positive = negative = 0
        peak = 0.0
        for row in sorted(grouped[index], key=lambda item: (str(item["event_time"]), str(item["event_id"]))):
            current = float(row["current_ka"])
            positive += current > 0
            negative += current < 0
            peak = max(peak, abs(current))
            event = {
                "cell_id": int(row["cell_id"]),
                "row": int(row["row"]),
                "col": int(row["col"]),
                "current_ka": current,
                "event_time": str(row["event_time"]),
                "in_grid": True,
            }
            if "stroke_type" in row:
                event["stroke_type"] = row["stroke_type"]
            events.append(event)
        frame_time = start.isoformat(timespec="milliseconds")
        frames.append(
            {
                "mode": "observation_replay",
                "is_mock": False,
                "source_kind": "csv_historical_observation",
                "status": "playing",
                "frame_index": index,
                "frame_count": WINDOWS,
                "frame_time": frame_time,
                "progress": (index + 1) / WINDOWS,
                "replay_ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "observation": {
                    "schema_version": "observation.frame.v2",
                    "frame_time": frame_time,
                    "window_start": frame_time,
                    "window_end": end_time.isoformat(timespec="milliseconds"),
                    "events": events,
                    "summary": {
                        "in_grid_count": len(events),
                        "out_of_grid_count": outside[index],
                        "positive_count": positive,
                        "negative_count": negative,
                        "max_abs_current_ka": peak if events else None,
                    },
                },
            }
        )
    return frames


def _canonical_cells(cells: list[tuple[int, dict[str, Any]]]) -> str:
    return "".join(
        f"{cell},{row['event_count']},{'null' if row['max_abs_current_ka'] is None else str(float(row['max_abs_current_ka']))}\n"
        for cell, row in cells
    )


def assemble_windows(rows: Iterable[dict[str, Any]], config: GatewayConfig) -> dict[str, Any]:
    stable = _stable_rows(rows)
    allowed = {"CELL", "WINDOW_COMPLETE", "RUN_COMPLETE"}
    if any(row.get("type") not in allowed for row in stable):
        raise GatewayError("Window topic contains an unsupported record type")
    markers = {int(r["window_index"]): r for r in stable if r["type"] == "WINDOW_COMPLETE"}
    cells = {(int(r["window_index"]), int(r["cell_id"])): r for r in stable if r["type"] == "CELL"}
    completed = [r for r in stable if r["type"] == "RUN_COMPLETE"]
    if (
        set(markers) != set(range(WINDOWS))
        or len(completed) != 1
        or completed[0].get("windows") != WINDOWS
    ):
        raise GatewayError("The stream has no complete 96-window marker")
    run_id = completed[0].get("run_id")
    if completed[0].get("key") != f"{run_id}/run-complete":
        raise GatewayError("Invalid run completion key")
    frames: list[dict[str, Any]] = []
    base = config.window_start.timestamp()
    for index in range(WINDOWS):
        marker = markers[index]
        if marker.get("key") != f"{run_id}/complete/{index}":
            raise GatewayError("Invalid window completion key")
        subset = sorted((cell, row) for (window, cell), row in cells.items() if window == index)
        if (
            marker.get("source_sha256") != config.source_sha256
            or marker.get("data_version") != config.data_version
        ):
            raise GatewayError("Window source identity mismatch")
        start = datetime.fromtimestamp(base + index * STEP_SECONDS, START.tzinfo)
        end = datetime.fromtimestamp(base + (index + 1) * STEP_SECONDS, START.tzinfo)
        if _iso_seconds(marker["window_start"]) != start.isoformat(
            timespec="seconds"
        ) or _iso_seconds(marker["window_end"]) != end.isoformat(timespec="seconds"):
            raise GatewayError("Window bounds mismatch")
        for cell, row in subset:
            if row.get("key") != f"{run_id}/{index}/{cell}/{config.data_version}":
                raise GatewayError("Cell stable key mismatch")
            if (
                row.get("source_sha256") != config.source_sha256
                or row.get("data_version") != config.data_version
            ):
                raise GatewayError("Cell source identity mismatch")
            peak = row.get("max_abs_current_ka")
            if (
                not 0 <= cell < CELLS
                or row.get("event_count", 0) <= 0
                or row.get("window_complete")
                or peak is not None
                and (not math.isfinite(peak) or peak < 0)
            ):
                raise GatewayError("Invalid sparse cell")
        canonical = _canonical_cells(subset)
        if marker.get("cells_sha256") != hashlib.sha256(canonical.encode()).hexdigest():
            raise GatewayError("Window cells hash mismatch")
        if marker.get("nonempty_cells") != len(subset) or marker.get("event_count") != sum(
            r["event_count"] for _, r in subset
        ):
            raise GatewayError("Window marker counts mismatch")
        if (
            marker.get("zero_cell_count") != CELLS - len(subset)
            or marker.get("grid_rows") != GRID_ROWS
            or marker.get("grid_cols") != GRID_COLS
            or marker.get("zero_cell_peak") != "null"
        ):
            raise GatewayError("Window marker grid metadata mismatch")
        count_grid = [0] * CELLS
        peak_grid: list[float | None] = [None] * CELLS
        for cell, row in subset:
            count_grid[cell] = int(row["event_count"])
            peak_grid[cell] = row["max_abs_current_ka"]
        frames.append(
            {
                "window_index": index,
                "window_start": start.isoformat(timespec="seconds"),
                "window_end": end.isoformat(timespec="seconds"),
                "run_id": run_id,
                "data_version": config.data_version,
                "source_sha256": config.source_sha256,
                "window_complete": True,
                "nonempty_cells": len(subset),
                "event_count": sum(count_grid),
                "count_grid": count_grid,
                "peak_grid": peak_grid,
            }
        )
    return {
        "run_id": run_id,
        "source_sha256": config.source_sha256,
        "data_version": config.data_version,
        "grid_rows": GRID_ROWS,
        "grid_cols": GRID_COLS,
        "windows": frames,
        "complete": True,
    }


def validate_prediction(record: dict[str, Any], config: GatewayConfig) -> dict[str, Any]:
    required = (
        "product",
        "head",
        "frame_time",
        "valid_start",
        "valid_end",
        "window_frames",
        "grid_rows",
        "grid_cols",
        "probability_grid",
        "conditional_count_grid",
        "conditional_peak_ka_grid",
        "model_version",
        "data_version",
        "artifact_frame_sha256",
        "frame_sha256",
        "sidecar_sha256",
        "freeze_id",
        "manifest_sha256",
        "is_mock",
    )
    if any(key not in record for key in required):
        raise GatewayError("Prediction frame is missing required provenance")
    if record["is_mock"] is not False or record["data_version"] != config.data_version:
        raise GatewayError("Mock or wrong-version prediction rejected")
    if record["grid_rows"] != GRID_ROWS or record["grid_cols"] != GRID_COLS:
        raise GatewayError("Prediction grid dimensions mismatch")
    for name in ("probability_grid", "conditional_count_grid", "conditional_peak_ka_grid"):
        values = record[name]
        if len(values) != CELLS or any(not math.isfinite(float(v)) or float(v) < 0 for v in values):
            raise GatewayError(f"Invalid prediction grid {name}")
    if any(float(v) > 1 for v in record["probability_grid"]):
        raise GatewayError("Prediction probability outside [0,1]")
    for name in (
        "artifact_frame_sha256",
        "frame_sha256",
        "sidecar_sha256",
        "freeze_id",
        "manifest_sha256",
    ):
        if not isinstance(record[name], str) or len(record[name]) != 64:
            raise GatewayError(f"Invalid prediction hash {name}")
    if config.verify_local_prediction:
        try:
            from realtime.kafka_producer import load_prediction_frame

            key, expected = load_prediction_frame()
        except Exception as exc:
            raise GatewayError(f"Frozen model artifacts cannot be verified: {exc}") from exc
        for name in (
            "frame_sha256",
            "sidecar_sha256",
            "artifact_frame_sha256",
            "freeze_id",
            "manifest_sha256",
            "model_version",
        ):
            if record.get(name) != expected.get(name):
                raise GatewayError(f"Prediction {name} differs from frozen artifact")
        if (
            record.get("frame_time") != expected.get("frame_time")
            or record.get("product") != expected.get("product")
            or record.get("head") != expected.get("head")
        ):
            raise GatewayError("Prediction identity differs from frozen artifact")
    return {
        "product": record["product"],
        "head": record["head"],
        "frame_time": record["frame_time"],
        "valid_start": record["valid_start"],
        "valid_end": record["valid_end"],
        "model_version": record["model_version"],
        "data_version": record["data_version"],
        "frame_sha256": record["frame_sha256"],
        "sidecar_sha256": record["sidecar_sha256"],
        "freeze_id": record["freeze_id"],
        "manifest_sha256": record["manifest_sha256"],
        "is_mock": False,
        "probability_grid": record["probability_grid"],
        "conditional_count_grid": record["conditional_count_grid"],
        "conditional_peak_ka_grid": record["conditional_peak_ka_grid"],
        "threshold": record.get("threshold"),
    }


@dataclass
class GatewayState:
    config: GatewayConfig
    reader: TopicReader
    snapshot: dict[str, Any] = field(
        default_factory=lambda: {"status": "unavailable", "reason": "not_loaded", "frames": []}
    )
    last_offsets: dict[str, int] = field(default_factory=dict)
    last_error: str | None = None
    refreshed_at: str | None = None
    observation_frames: list[dict[str, Any]] = field(default_factory=list)

    managed: bool = False
    _lock: Any = field(default_factory=threading.Lock)

    def refresh(self, force: bool = False) -> dict[str, Any]:
        with self._lock:
            return self._refresh(force)

    def _refresh(self, force: bool) -> dict[str, Any]:
        try:
            if self.managed:
                # Keep the diagnostic dashboard on its original date. A monthly
                # topic contains thirty runs and must never be assembled as one.
                from realtime.kafka_month import current, day_records
                info = current()
                names = info["topics"]
                self.config.window_topic = names["windows"]
                self.config.events_topic = names["events"]
                self.config.prediction_topic = names["prediction"]
                window_offset = info["windows_offset"]
                event_offset = info["events_offset"]
                prediction_offset, prediction_rows = self.reader.read(names["prediction"])
                if prediction_offset != info["prediction_offset"]:
                    raise GatewayError("Prediction topic offset changed")
            else:
                window_offset, window_rows = self.reader.read(self.config.window_topic)
                prediction_offset, prediction_rows = self.reader.read(self.config.prediction_topic)
                event_offset = 0
                event_rows: list[dict[str, Any]] = []
                if self.config.events_topic:
                    event_offset, event_rows = self.reader.read(self.config.events_topic)
            if not force and self.snapshot.get("status") == "ready" and self.last_offsets == {
                self.config.window_topic: window_offset,
                self.config.prediction_topic: prediction_offset,
                **({self.config.events_topic: event_offset} if self.config.events_topic else {}),
            }:
                return self.snapshot
            if self.managed:
                window_rows, event_rows = day_records(info, START.date().isoformat())
            assembled = assemble_windows(window_rows, self.config)
            predictions = _latest_rows(prediction_rows)
            if not predictions:
                raise GatewayError("No frozen prediction frame is available")
            prediction = validate_prediction(predictions[-1], self.config)
            observations = (
                assemble_observation_frames(event_rows, self.config) if self.config.events_topic else []
            )
            self.snapshot = {
                "status": "ready",
                "refreshed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "window_topic": self.config.window_topic,
                "prediction_topic": self.config.prediction_topic,
                "window_offset": window_offset,
                "prediction_offset": prediction_offset,
                "run_id": assembled["run_id"],
                "source_sha256": assembled["source_sha256"],
                "data_version": assembled["data_version"],
                "grid_rows": GRID_ROWS,
                "grid_cols": GRID_COLS,
                "window_count": WINDOWS,
                "prediction": prediction,
                "events_topic": self.config.events_topic,
                "observation_count": len(observations),
                "frames": [
                    {
                        key: frame[key]
                        for key in (
                            "window_index",
                            "window_start",
                            "window_end",
                            "event_count",
                            "nonempty_cells",
                            "window_complete",
                        )
                    }
                    for frame in assembled["windows"]
                ],
                "_assembled": assembled,
            }
            self.observation_frames = observations
            self.last_offsets = {
                self.config.window_topic: window_offset,
                self.config.prediction_topic: prediction_offset,
            }
            if self.config.events_topic:
                self.last_offsets[self.config.events_topic] = event_offset
            self.last_error = None
        except Exception as exc:
            self.snapshot = {"status": "unavailable", "reason": str(exc), "frames": []}
            self.observation_frames = []
            self.last_error = str(exc)
        self.refreshed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return self.snapshot

    def public_snapshot(self) -> dict[str, Any]:
        result = {
            key: value
            for key, value in self.snapshot.items()
            if key not in {"_assembled", "prediction"}
        }
        prediction = self.snapshot.get("prediction")
        if prediction is not None:
            result["prediction"] = {
                key: value
                for key, value in prediction.items()
                if key
                not in {"probability_grid", "conditional_count_grid", "conditional_peak_ka_grid"}
            }
        return result

    def prediction(self) -> dict[str, Any]:
        if self.snapshot.get("status") != "ready":
            raise GatewayError(self.snapshot.get("reason", "unavailable"))
        return self.snapshot["prediction"]

    def public_frame(self, index: int) -> dict[str, Any]:
        if self.snapshot.get("status") != "ready":
            raise GatewayError(self.snapshot.get("reason", "unavailable"))
        frames = self.snapshot["_assembled"]["windows"]
        if not 0 <= index < len(frames):
            raise GatewayError(f"window_index must be in [0,{len(frames) - 1}]")
        return frames[index]

    def public_observation(self, index: int) -> dict[str, Any]:
        if self.snapshot.get("status") != "ready" or not self.observation_frames:
            raise GatewayError("Kafka observation frames are unavailable")
        if not 0 <= index < len(self.observation_frames):
            raise GatewayError(f"window_index must be in [0,{len(self.observation_frames) - 1}]")
        return self.observation_frames[index]


def create_app(state: GatewayState) -> FastAPI:
    app = FastAPI(title="Lightning Kafka Gateway", version="step7-v1")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:8876", "http://localhost:8876"],
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @app.get("/atlas-managed", include_in_schema=False)
    async def managed():
        return {"version": 2 if state.managed else 0}

    if state.managed:
        @app.get("/june/sse")
        def june_sse(day: str):
            from realtime.kafka_month import DAYS, day_stream
            if day not in DAYS:
                return JSONResponse({"status": "invalid_day"}, status_code=422)
            return StreamingResponse(day_stream(day), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-store"})

    @app.get("/dashboard", include_in_schema=False)
    def dashboard() -> FileResponse:
        return FileResponse(ROOT / "realtime/kafka_dashboard.html")

    @app.get("/health")
    def health() -> dict[str, Any]:
        state.refresh()
        return {
            "service": "lightning-kafka-gateway",
            "step": 7,
            "status": state.snapshot.get("status"),
            "reason": state.snapshot.get("reason"),
            "refreshed_at": state.refreshed_at,
        }

    @app.get("/snapshot")
    def snapshot() -> JSONResponse:
        state.refresh()
        return JSONResponse(
            state.public_snapshot(),
            status_code=200 if state.snapshot.get("status") == "ready" else 503,
        )

    @app.get("/frame/{window_index}")
    def frame(window_index: int) -> JSONResponse:
        state.refresh()
        try:
            return JSONResponse(state.public_frame(window_index))
        except GatewayError as exc:
            return JSONResponse({"status": "unavailable", "reason": str(exc)}, status_code=503)

    @app.get("/prediction")
    def prediction() -> JSONResponse:
        state.refresh()
        try:
            return JSONResponse(state.prediction())
        except GatewayError as exc:
            return JSONResponse({"status": "unavailable", "reason": str(exc)}, status_code=503)

    async def stream(once: bool = False):
        sent_generation: str | None = None
        while True:
            await asyncio.to_thread(state.refresh)
            public = state.public_snapshot()
            generation = f"{public.get('status')}:{public.get('refreshed_at')}"
            if generation != sent_generation:
                sent_generation = generation
                yield f"event: status\ndata: {json.dumps({k: v for k, v in public.items() if k not in {'frames', 'prediction'}}, ensure_ascii=False)}\n\n"
                if public.get("status") == "ready":
                    for item in public["frames"]:
                        frame_data = state.public_frame(item["window_index"])
                        yield f"event: frame\ndata: {json.dumps(frame_data, ensure_ascii=False, separators=(',', ':'))}\n\n"
                        if state.observation_frames:
                            observation = state.public_observation(item["window_index"])
                            yield f"event: observation\ndata: {json.dumps(observation, ensure_ascii=False, separators=(',', ':'))}\n\n"
                    yield 'event: complete\ndata: {"status":"complete","window_count":96}\n\n'
                if once:
                    return
            if once:
                return
            await asyncio.sleep(state.config.poll_seconds)

    @app.get("/sse")
    async def sse(once: bool = Query(False)):
        return StreamingResponse(
            stream(once),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


def _cli() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window-topic", required=True)
    parser.add_argument("--atlas-managed", action="store_true")
    parser.add_argument("--prediction-topic", default="risk-predictions")
    parser.add_argument("--events-topic", default=None)
    parser.add_argument("--bootstrap", default="kafka:9092")
    parser.add_argument("--container", default="lightning-kafka")
    parser.add_argument("--port", type=int, default=28877)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument(
        "--once", action="store_true", help="validate topics and print a compact JSON result"
    )
    args = parser.parse_args()
    config = GatewayConfig(
        window_topic=args.window_topic,
        prediction_topic=args.prediction_topic,
        events_topic=args.events_topic,
        bootstrap=args.bootstrap,
        container=args.container,
    )
    state = GatewayState(config, ConsoleTopicReader(args.container, args.bootstrap), managed=args.atlas_managed)
    state.refresh(force=True)
    if args.once:
        print(json.dumps(state.public_snapshot(), ensure_ascii=False, separators=(",", ":")))
        return 0 if state.snapshot.get("status") == "ready" else 2
    import uvicorn

    uvicorn.run(create_app(state), host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
