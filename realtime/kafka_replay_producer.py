"""Replay verified observations and all frozen forecast products into isolated Kafka topics.

This producer is deliberately separate from ``kafka_producer.py``.  It consumes the
immutable ``results/forecast_exports`` index, keeps the source event time, and adds
the wall-clock publication time as ``replay_ts``.  Observation and prediction
records share one replay clock, while each record is written to its own topic.

The default mode performs a complete read-only preflight.  ``--publish`` is
required to write anything, and publication uses a caller supplied or generated
topic suffix so existing topics are never touched.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
import subprocess
import sys
import time as time_module
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Iterator
from zoneinfo import ZoneInfo

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from realtime.kafka_producer import (
    DATA_VERSION,
    GRID_COLS,
    GRID_ROWS,
    SOURCE,
    SOURCE_AUDIT,
    _event_time,
    _parse_float,
    _parse_int,
    load_json,
    sha256_file,
    verify_source,
)

ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = ROOT / "results" / "forecast_exports"
INDEX_PATH = EXPORT_DIR / "index.json"
VALIDATION_PATHS = tuple(EXPORT_DIR.glob("validation-*.json"))
LOCAL_TZ = ZoneInfo("Asia/Shanghai")
CELLS = GRID_ROWS * GRID_COLS
PRODUCTS = ("1h_24", "3h_8", "1h_3h")
EXPECTED_PRODUCT_COUNTS = {"1h_24": 48, "3h_8": 16, "1h_3h": 4}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ForecastExport:
    stem: str
    identity: dict[str, Any]
    sidecar_sha256: str
    frame_path: Path
    sidecar_path: Path
    verification_path: Path


@dataclass(frozen=True)
class ReplayItem:
    event_time: datetime
    kind: str
    payload: dict[str, Any]
    key: str
    order: int


def parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    return parsed.astimezone(LOCAL_TZ)


def _require_sha(value: Any, field: str) -> str:
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise ValueError(f"{field} must be a lowercase SHA-256 digest")
    return value


def _flatten_grid(value: Any, field: str) -> list[float]:
    if not isinstance(value, list) or len(value) != GRID_ROWS:
        raise ValueError(f"{field} must have {GRID_ROWS} rows")
    flat: list[float] = []
    for row in value:
        if not isinstance(row, list) or len(row) != GRID_COLS:
            raise ValueError(f"{field} must have {GRID_ROWS}x{GRID_COLS} cells")
        for cell in row:
            number = float(cell)
            if not math.isfinite(number) or number < 0:
                raise ValueError(f"{field} contains a non-finite or negative value")
            flat.append(number)
    return flat


def _read_json(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read JSON artifact {path.name}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"JSON artifact {path.name} must be an object")
    return payload


def load_exports(products: Iterable[str] = PRODUCTS) -> tuple[list[ForecastExport], dict[str, Any]]:
    selected = tuple(products)
    if not selected or any(product not in PRODUCTS for product in selected):
        raise ValueError(f"products must be chosen from {', '.join(PRODUCTS)}")
    if not INDEX_PATH.is_file() or len(VALIDATION_PATHS) != 1:
        raise ValueError("forecast export index or validation summary is missing")
    index_hash = sha256_file(INDEX_PATH)
    index = _read_json(INDEX_PATH)
    if index.get("schema_version") != "m6-index-1" or not isinstance(index.get("entries"), list):
        raise ValueError("unexpected forecast export index format")
    validation = _read_json(VALIDATION_PATHS[0])
    if validation.get("index_sha256") != index_hash:
        raise ValueError("forecast export index SHA-256 does not match validation summary")
    freeze_id = _require_sha(validation.get("freeze_id"), "freeze_id")
    exports: list[ForecastExport] = []
    seen: set[tuple[str, int, str]] = set()
    for entry in index["entries"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("identity"), dict):
            raise ValueError("forecast export index contains a malformed entry")
        identity = entry["identity"]
        product = identity.get("product")
        if product not in selected:
            continue
        head = identity.get("head")
        frame_time = identity.get("frame_time")
        if not isinstance(head, int) or head < 1 or not isinstance(frame_time, str):
            raise ValueError("forecast export identity is missing product, head, or frame_time")
        key = (product, head, frame_time)
        if key in seen:
            raise ValueError(f"duplicate forecast export identity {key}")
        seen.add(key)
        stem = entry.get("stem")
        sidecar_hash = _require_sha(entry.get("sidecar_sha256"), "sidecar_sha256")
        if not isinstance(stem, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", stem):
            raise ValueError("forecast export stem contains unsafe characters")
        frame_path = EXPORT_DIR / f"{stem}.frame.json"
        sidecar_path = EXPORT_DIR / f"{stem}.sidecar.json"
        verification_path = EXPORT_DIR / f"{stem}.verification.json"
        for path in (frame_path, sidecar_path, verification_path):
            if not path.is_file():
                raise ValueError(f"forecast export artifact is missing: {path.name}")
        if sha256_file(sidecar_path) != sidecar_hash:
            raise ValueError(f"sidecar SHA-256 mismatch for {stem}")
        sidecar = _read_json(sidecar_path)
        if sidecar.get("identity") != identity:
            raise ValueError(f"sidecar identity mismatch for {stem}")
        verification = _read_json(verification_path)
        if verification.get("sidecar_sha256") != sidecar_hash:
            raise ValueError(f"verification sidecar hash mismatch for {stem}")
        frame = _read_json(frame_path)
        if frame.get("product") != product or frame.get("frame_time") != frame_time:
            raise ValueError(f"frame identity mismatch for {stem}")
        exports.append(ForecastExport(stem, identity, sidecar_hash, frame_path, sidecar_path, verification_path))
    expected = {product: EXPECTED_PRODUCT_COUNTS[product] for product in selected}
    actual: dict[str, int] = {}
    for export in exports:
        actual[export.identity["product"]] = actual.get(export.identity["product"], 0) + 1
    if actual != expected:
        raise ValueError(f"forecast product counts mismatch: expected {expected}, got {actual}")
    exports.sort(key=lambda item: (parse_datetime(item.identity["frame_time"]), item.identity["product"], item.identity["head"]))
    metadata = {
        "index_sha256": index_hash,
        "freeze_id": freeze_id,
        "products": list(selected),
        "counts": actual,
        "min_frame_time": min(parse_datetime(item.identity["frame_time"]) for item in exports),
        "max_valid_end": max(parse_datetime(item.identity["valid_end"]) for item in exports),
    }
    return exports, metadata


def load_prediction_record(export: ForecastExport, *, run_id: str, replay_index: int) -> tuple[str, dict[str, Any]]:
    frame = _read_json(export.frame_path)
    sidecar = _read_json(export.sidecar_path)
    identity = export.identity
    probability = _flatten_grid(frame.get("probability_grid"), "probability_grid")
    conditional_count = _flatten_grid(sidecar.get("conditional_count"), "conditional_count")
    conditional_peak = _flatten_grid(sidecar.get("conditional_peak_ka"), "conditional_peak_ka")
    if any(value > 1 for value in probability):
        raise ValueError(f"probability outside [0,1] for {export.stem}")
    calibration = str(identity["calibration_version"]).split("-", 1)
    if len(calibration) != 2 or calibration[0] not in {"raw", "temperature", "platt", "isotonic"}:
        raise ValueError(f"unsupported calibration version for {export.stem}")
    calibration_method, calibration_sha = calibration
    payload = {
        "schema_version": "replay-1.0",
        "message_type": "prediction",
        "run_id": run_id,
        "replay_index": replay_index,
        "event_time": identity["frame_time"],
        "replay_ts": None,
        "product": identity["product"],
        "head": identity["head"],
        "valid_start": identity["valid_start"],
        "valid_end": identity["valid_end"],
        "grid_rows": GRID_ROWS,
        "grid_cols": GRID_COLS,
        "probability_grid": probability,
        "conditional_count_grid": conditional_count,
        "conditional_peak_ka_grid": conditional_peak,
        "lightning_points": frame.get("lightning_points", []),
        "line_risks": frame.get("line_risks", []),
        "model_version": identity["model_version"],
        "data_version": identity["data_version"],
        "calibration_method": calibration_method,
        "calibration_parameter_sha256": calibration_sha,
        "threshold": float(identity["threshold"]),
        "artifact_frame_sha256": _require_sha(identity["frame_sha256"], "frame_sha256"),
        "frame_sha256": _require_sha(identity["frame_sha256"], "frame_sha256"),
        "sidecar_sha256": export.sidecar_sha256,
        "freeze_id": _require_sha(identity.get("calibration_source", "").split("-", 1)[-1], "calibration_source"),
        "export_index_sha256": sha256_file(INDEX_PATH),
        "source_export_stem": export.stem,
        "is_mock": False,
    }
    if payload["data_version"] != DATA_VERSION:
        raise ValueError(f"unexpected data_version in {export.stem}")
    key = f"{identity['product']}/{identity['head']}/{identity['frame_time']}"
    return key, payload


def iter_observation_records(source_hash: str, start: datetime, end: datetime, run_id: str) -> Iterator[tuple[str, dict[str, Any], datetime]]:
    with SOURCE.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"time", "current_ka", "stroke_type", "row", "col", "cell_id", "in_grid"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"CSV header is missing {sorted(required - set(reader.fieldnames or []))}")
        for row_number, row in enumerate(reader, start=2):
            event_time = parse_datetime(row["time"])
            if event_time < start or event_time > end:
                continue
            event_id = hashlib.sha256(f"{source_hash}:{row_number}".encode("ascii")).hexdigest()
            record: dict[str, Any] = {
                "schema_version": "1.0",
                "event_id": event_id,
                "event_time": _event_time(row["time"]),
                "replay_ts": None,
                "row": _parse_int(row["row"], "row"),
                "col": _parse_int(row["col"], "col"),
                "cell_id": _parse_int(row["cell_id"], "cell_id"),
                "current_ka": _parse_float(row["current_ka"], "current_ka"),
                "stroke_type": row["stroke_type"],
                "in_grid": bool(int(row["in_grid"])),
                "data_version": DATA_VERSION,
                "source_sha256": source_hash,
                "source_row": row_number,
                "run_id": run_id,
            }
            for optional in ("lon", "lat", "x_m", "y_m"):
                if optional in row:
                    record[optional] = _parse_float(row[optional], optional)
            yield event_id, record, event_time


def build_items(
    exports: list[ForecastExport],
    source_hash: str,
    start: datetime,
    end: datetime,
    run_id: str,
) -> tuple[list[ReplayItem], dict[str, int]]:
    items: list[ReplayItem] = []
    observation_count = 0
    for key, record, event_time in iter_observation_records(source_hash, start, end, run_id):
        items.append(ReplayItem(event_time, "observation", record, key, observation_count))
        observation_count += 1
    prediction_count = 0
    for export in exports:
        event_time = parse_datetime(export.identity["frame_time"])
        if start <= event_time <= end:
            key, record = load_prediction_record(export, run_id=run_id, replay_index=prediction_count)
            items.append(ReplayItem(event_time, "prediction", record, key, prediction_count))
            prediction_count += 1
    if not items:
        raise ValueError("no observation or prediction records fall inside the replay interval")
    items.sort(key=lambda item: (item.event_time, 0 if item.kind == "prediction" else 1, item.order))
    return items, {"observations": observation_count, "predictions": prediction_count}


def _producer(container: str, topic: str):
    command = [
        "docker", "exec", "-i", container,
        "/opt/kafka/bin/kafka-console-producer.sh",
        "--bootstrap-server", "localhost:9092", "--topic", topic,
        "--property", "parse.key=true", "--property", "key.separator=\t",
        "--producer-property", "acks=all",
        "--producer-property", "enable.idempotence=true",
        "--producer-property", "compression.type=gzip",
    ]
    process = subprocess.Popen(command, stdin=subprocess.PIPE)
    if process.stdin is None:
        raise RuntimeError(f"cannot open Kafka producer for {topic}")
    return process


def _send(process: subprocess.Popen, key: str, payload: dict[str, Any]) -> None:
    assert process.stdin is not None
    process.stdin.write((key + "\t" + json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8"))


def _close(processes: Iterable[subprocess.Popen]) -> None:
    for process in processes:
        if process.stdin is not None:
            process.stdin.close()
    for process in processes:
        code = process.wait()
        if code:
            raise RuntimeError(f"Kafka console producer exited with status {code}")


def topic_names(topic_prefix: str) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", topic_prefix):
        raise ValueError("topic prefix contains unsafe characters")
    return {
        "events": f"lightning-events-replay-step8-{topic_prefix}",
        "predictions": f"risk-predictions-replay-step8-{topic_prefix}",
        "control": f"replay-control-step8-{topic_prefix}",
    }


def replay(
    items: list[ReplayItem],
    counts: dict[str, int],
    source_hash: str,
    metadata: dict[str, Any],
    run_id: str,
    topic_prefix: str,
    container: str,
    speed: float,
) -> dict[str, Any]:
    topics = topic_names(topic_prefix)
    begin_time = datetime.now(LOCAL_TZ)
    control = _producer(container, topics["control"])
    events = _producer(container, topics["events"])
    predictions = _producer(container, topics["predictions"])
    processes = (control, events, predictions)
    begin = {
        "schema_version": "replay-1.0",
        "message_type": "BEGIN",
        "run_id": run_id,
        "replay_ts": begin_time.isoformat(timespec="milliseconds"),
        "event_start": items[0].event_time.isoformat(timespec="milliseconds"),
        "event_end": items[-1].event_time.isoformat(timespec="milliseconds"),
        "speed": speed,
        "observation_count": counts["observations"],
        "prediction_count": counts["predictions"],
        "products": metadata["products"],
        "source_sha256": source_hash,
        "data_version": DATA_VERSION,
        "index_sha256": metadata["index_sha256"],
        "freeze_id": metadata["freeze_id"],
        "is_mock": False,
    }
    try:
        _send(control, run_id, begin)
        wall_start = time_module.monotonic()
        source_start = items[0].event_time
        for item in items:
            due = max(0.0, (item.event_time - source_start).total_seconds() / speed)
            remaining = due - (time_module.monotonic() - wall_start)
            if remaining > 0:
                time_module.sleep(remaining)
            replay_ts = datetime.now(LOCAL_TZ).isoformat(timespec="milliseconds")
            item.payload["replay_ts"] = replay_ts
            if item.kind == "observation":
                _send(events, item.key, item.payload)
            else:
                _send(predictions, item.key, item.payload)
        end = {
            "schema_version": "replay-1.0",
            "message_type": "END",
            "run_id": run_id,
            "replay_ts": datetime.now(LOCAL_TZ).isoformat(timespec="milliseconds"),
            "observation_count": counts["observations"],
            "prediction_count": counts["predictions"],
            "source_sha256": source_hash,
            "index_sha256": metadata["index_sha256"],
            "is_mock": False,
        }
        _send(control, run_id, end)
    except BaseException:
        for process in processes:
            process.kill()
        for process in processes:
            process.wait()
        raise
    _close(processes)
    return {"topics": topics, "run_id": run_id, "counts": counts, "speed": speed}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--products", default=",".join(PRODUCTS), help="comma-separated product list")
    parser.add_argument("--start", help="local ISO-8601 replay start, default is earliest exported frame")
    parser.add_argument("--end", help="local ISO-8601 replay end, default is latest exported valid_end")
    parser.add_argument("--speed", type=float, default=100_000.0, help="replay speed multiplier, must be positive")
    parser.add_argument("--topic-prefix", required=True, help="unique suffix for three isolated topics")
    parser.add_argument("--container", default="lightning-kafka")
    parser.add_argument("--publish", action="store_true", help="write to the three isolated Kafka topics")
    args = parser.parse_args(argv)
    if args.speed <= 0 or not math.isfinite(args.speed):
        parser.error("--speed must be a finite positive number")
    products = tuple(dict.fromkeys(item.strip() for item in args.products.split(",") if item.strip()))
    exports, metadata = load_exports(products)
    start = parse_datetime(args.start) if args.start else metadata["min_frame_time"]
    end = parse_datetime(args.end) if args.end else metadata["max_valid_end"]
    if end < start:
        parser.error("--end must be after --start")
    source_hash = verify_source()
    items, counts = build_items(exports, source_hash, start, end, args.run_id)
    preflight = {
        "preflight": "passed",
        "run_id": args.run_id,
        "products": list(products),
        "start": start.isoformat(timespec="seconds"),
        "end": end.isoformat(timespec="seconds"),
        "source_sha256": source_hash,
        "index_sha256": metadata["index_sha256"],
        "freeze_id": metadata["freeze_id"],
        "counts": counts,
        "topics": topic_names(args.topic_prefix),
        "speed": args.speed,
        "publish": args.publish,
    }
    print(json.dumps(preflight, ensure_ascii=False, separators=(",", ":")), flush=True)
    if args.publish:
        print(json.dumps(replay(items, counts, source_hash, metadata, args.run_id, args.topic_prefix, args.container, args.speed), ensure_ascii=False, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
