"""Publish a bounded replay of verified local lightning observations and one frozen forecast frame.

The script uses the Kafka console producer shipped in the isolated project
container, so it adds no Python Kafka dependency to the dashboard environment.
It validates all source/model artifacts before opening either Kafka producer.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import subprocess
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "02_原始数据" / "lightning_points_202606.csv"
SOURCE_AUDIT = ROOT / "model_training" / "local_outputs" / "issue6_v2" / "source_audit.json"
FORECAST_DIR = ROOT / "results" / "forecast_history" / "june-2026"
FROZEN_MANIFEST = ROOT / "model_training" / "experiments" / "issue10" / "frozen" / "manifest.json"
LOCAL_TZ = ZoneInfo("Asia/Shanghai")
DATA_VERSION = "csv-v2-202606"
GRID_ROWS, GRID_COLS = 65, 71
FRAME_FLOATS = 3 * GRID_ROWS * GRID_COLS
FRAME_BYTES = FRAME_FLOATS * 4
PREDICTION_PRODUCT = "1h_3h"
PREDICTION_HEAD = 1
PREDICTION_DATE = date(2026, 6, 15)
PREDICTION_TIME = time(12, 0)
EXPECTED_SOURCE_ROWS = 378_741
EXPECTED_DAY_ROWS = 12_168
EXPECTED_DAY_IN_GRID = 12_076


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_source() -> str:
    audit = load_json(SOURCE_AUDIT)
    expected = audit.get("tables", {}).get(SOURCE.name, {})
    if not audit.get("ok") or expected.get("rows") != EXPECTED_SOURCE_ROWS:
        raise ValueError("source audit is missing, failed, or has an unexpected row count")
    actual = sha256_file(SOURCE)
    if actual != expected.get("sha256"):
        raise ValueError(f"source SHA-256 mismatch: expected {expected.get('sha256')}, got {actual}")
    return actual


def _parse_int(value: str, name: str) -> int | None:
    if value == "":
        return None
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"invalid integer in {name}: {value!r}") from exc


def _parse_float(value: str, name: str) -> float | None:
    if value == "":
        return None
    try:
        result = float(value)
    except ValueError as exc:
        raise ValueError(f"invalid number in {name}: {value!r}") from exc
    if not math.isfinite(result):
        raise ValueError(f"non-finite number in {name}")
    return result


def _event_time(value: str) -> str:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    return parsed.isoformat(timespec="milliseconds")


def validate_day(source_hash: str, day: date) -> tuple[int, int]:
    total = in_grid = 0
    with SOURCE.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"time", "current_ka", "stroke_type", "row", "col", "cell_id", "in_grid"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError(f"CSV header is missing {sorted(required - set(reader.fieldnames or []))}")
        for row in reader:
            parsed = datetime.fromisoformat(row["time"])
            if parsed.date() != day:
                continue
            _event_time(row["time"])
            _parse_float(row["current_ka"], "current_ka")
            flag = _parse_int(row["in_grid"], "in_grid")
            if flag not in (0, 1):
                raise ValueError(f"invalid in_grid flag {flag!r}")
            r, c, cell = (_parse_int(row[name], name) for name in ("row", "col", "cell_id"))
            if r is None or c is None or cell is None:
                raise ValueError(f"missing supplied cell coordinates at source row {reader.line_num}")
            if flag and (r is None or c is None or cell != r * GRID_COLS + c or not (0 <= r < GRID_ROWS and 0 <= c < GRID_COLS)):
                raise ValueError(f"invalid in-grid cell coordinates at source row {reader.line_num}")
            total += 1
            in_grid += flag
    if day == PREDICTION_DATE and (total != EXPECTED_DAY_ROWS or in_grid != EXPECTED_DAY_IN_GRID):
        raise ValueError(f"June 15 source counts changed: total={total}, in_grid={in_grid}")
    if total == 0:
        raise ValueError(f"no source events found for {day.isoformat()}")
    return total, in_grid


def iter_events(source_hash: str, day: date | None, run_id: str) -> Iterable[tuple[str, dict]]:
    replay_ts = datetime.now(LOCAL_TZ).isoformat(timespec="milliseconds")
    with SOURCE.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        for row_number, row in enumerate(reader, start=2):
            if day is not None and datetime.fromisoformat(row["time"]).date() != day:
                continue
            event_id = hashlib.sha256(f"{source_hash}:{row_number}".encode("ascii")).hexdigest()
            record = {
                "schema_version": "1.0",
                "event_id": event_id,
                "event_time": _event_time(row["time"]),
                "replay_ts": replay_ts,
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
            yield event_id, record


def load_prediction_frame() -> tuple[str, dict]:
    month = load_json(FORECAST_DIR / "month.json")
    if month.get("format") != "june-hindcast-v1" or month.get("start") != 24 or month.get("stop") != 2880:
        raise ValueError("unexpected frozen hindcast month metadata")
    if month.get("freeze_id") != "00ba739b0e51ef756f8010eb85082fa6dfe7f3f9105c09941d524d2a80212acc":
        raise ValueError("unexpected frozen model freeze_id")
    frozen_manifest = load_json(FROZEN_MANIFEST)
    frozen_id = frozen_manifest.pop("freeze_id", None)
    canonical = json.dumps(frozen_manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if frozen_id != month["freeze_id"] or hashlib.sha256(canonical.encode("utf-8")).hexdigest() != frozen_id:
        raise ValueError("frozen model manifest self-fingerprint is invalid")
    spec = month.get("products", {}).get(PREDICTION_PRODUCT, {})
    if spec.get("heads") != 2:
        raise ValueError("unexpected 1h_3h product head count")
    frozen_product = frozen_manifest.get("products", {}).get(PREDICTION_PRODUCT, {})
    if frozen_product.get("version") != spec.get("version") or frozen_product.get("heads", [{}])[0].get("window") != [0, 4]:
        raise ValueError("selected model product/head does not match its frozen manifest")
    calibration_method = frozen_product.get("method")
    calibration_spec = frozen_product["heads"][PREDICTION_HEAD - 1]["methods"][calibration_method]
    manifest_sha = sha256_file(FROZEN_MANIFEST)
    origin_time = datetime.combine(PREDICTION_DATE, PREDICTION_TIME, tzinfo=LOCAL_TZ)
    origin = int((origin_time - datetime(2026, 6, 1, tzinfo=LOCAL_TZ)).total_seconds() // 900)
    frame_index = origin - month["start"]
    if not 0 <= frame_index < month["stop"] - month["start"]:
        raise ValueError("selected prediction origin is outside the frozen output")
    raw_path = FORECAST_DIR / f"{PREDICTION_PRODUCT}.f32"
    hash_path = FORECAST_DIR / f"{PREDICTION_PRODUCT}.sha256"
    hash_blob = hash_path.read_bytes()
    if hashlib.sha256(hash_blob).hexdigest() != spec.get("index_sha256"):
        raise ValueError("prediction per-frame hash index does not match month.json")
    digest_offset = (frame_index * spec["heads"] + PREDICTION_HEAD - 1) * 32
    expected_frame_sha = hash_blob[digest_offset : digest_offset + 32].hex()
    if len(expected_frame_sha) != 64:
        raise ValueError("prediction frame hash entry is missing")
    byte_offset = (frame_index * spec["heads"] + PREDICTION_HEAD - 1) * FRAME_BYTES
    with raw_path.open("rb") as stream:
        stream.seek(byte_offset)
        raw = stream.read(FRAME_BYTES)
    if len(raw) != FRAME_BYTES or hashlib.sha256(raw).hexdigest() != expected_frame_sha:
        raise ValueError("selected frozen prediction frame failed its SHA-256 check")
    values = __import__("struct").unpack(f"<{FRAME_FLOATS}f", raw)
    probability = list(values[: GRID_ROWS * GRID_COLS])
    conditional_count = list(values[GRID_ROWS * GRID_COLS : 2 * GRID_ROWS * GRID_COLS])
    conditional_peak = list(values[2 * GRID_ROWS * GRID_COLS :])
    if any(not math.isfinite(v) for v in values):
        raise ValueError("prediction frame contains non-finite values")
    if any(v < 0 or v > 1 for v in probability) or any(v < 0 for v in conditional_count + conditional_peak):
        raise ValueError("prediction frame contains out-of-domain values")
    valid_start = origin_time
    valid_end = valid_start + timedelta(hours=1)
    key = f"{PREDICTION_PRODUCT}/{PREDICTION_HEAD}/{origin_time.isoformat(timespec='seconds')}"
    frame_payload = {
        "schema_version": "1.0",
        "product": PREDICTION_PRODUCT,
        "head": PREDICTION_HEAD,
        "frame_time": origin_time.isoformat(timespec="seconds"),
        "probability_grid": probability,
        "model_version": spec["version"],
        "data_version": DATA_VERSION,
        "is_mock": False,
    }
    sidecar_payload = {
        "identity": {
            "product": PREDICTION_PRODUCT,
            "head": PREDICTION_HEAD,
            "frame_time": origin_time.isoformat(timespec="seconds"),
            "model_version": spec["version"],
            "data_version": DATA_VERSION,
        },
        "conditional_count_grid": conditional_count,
        "conditional_peak_ka_grid": conditional_peak,
    }
    frame_sha = hashlib.sha256(json.dumps(frame_payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    sidecar_sha = hashlib.sha256(json.dumps(sidecar_payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    record = {
        **frame_payload,
        "valid_start": valid_start.isoformat(timespec="seconds"),
        "valid_end": valid_end.isoformat(timespec="seconds"),
        "window_frames": 4,
        "grid_rows": GRID_ROWS,
        "grid_cols": GRID_COLS,
        "conditional_count_grid": conditional_count,
        "conditional_peak_ka_grid": conditional_peak,
        "calibration_method": calibration_method,
        "calibration_parameter_sha256": calibration_spec["parameter_sha256"],
        "threshold": calibration_spec["threshold"],
        "artifact_frame_sha256": expected_frame_sha,
        "frame_sha256": frame_sha,
        "sidecar_sha256": sidecar_sha,
        "freeze_id": month["freeze_id"],
        "manifest_sha256": manifest_sha,
        "is_mock": False,
    }
    return key, record


def console_producer(container: str, topic: str, records: Iterable[tuple[str, dict]]) -> int:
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
    assert process.stdin is not None
    try:
        for key, record in records:
            line = key + "\t" + json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
            process.stdin.write(line.encode("utf-8"))
        process.stdin.close()
        return_code = process.wait()
    except BaseException:
        process.kill()
        process.wait()
        raise
    if return_code:
        raise RuntimeError(f"Kafka console producer exited with status {return_code} for {topic}")
    return return_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=date.fromisoformat, choices=[PREDICTION_DATE], default=PREDICTION_DATE)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--container", default="lightning-kafka")
    parser.add_argument("--publish", action="store_true", help="publish to the isolated local Kafka")
    args = parser.parse_args(argv)

    source_hash = verify_source()
    total, in_grid = validate_day(source_hash, args.date)
    prediction_key, prediction = load_prediction_frame()
    print(json.dumps({
        "preflight": "passed", "day": args.date.isoformat(), "source_sha256": source_hash,
        "events": total, "in_grid": in_grid, "out_of_grid": total - in_grid,
        "prediction_key": prediction_key, "prediction_frame_sha256": prediction["frame_sha256"],
        "frozen_model": prediction["model_version"], "publish": args.publish,
    }, ensure_ascii=False), flush=True)
    if not args.publish:
        return 0
    console_producer(args.container, "lightning-events", iter_events(source_hash, args.date, args.run_id))
    console_producer(args.container, "risk-predictions", [(prediction_key, prediction)])
    print(json.dumps({"published": True, "run_id": args.run_id, "event_count": total, "prediction_count": 1}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
