"""Consume and verify one isolated Kafka replay created by step 8 phase 1."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))
from realtime import kafka_replay_producer as replay

SCHEMA_DIR = ROOT / "realtime" / "kafka-flink" / "schemas"


def consume(container: str, topic: str, expected: int) -> list[tuple[str, dict[str, Any]]]:
    command = [
        "docker", "exec", container,
        "/opt/kafka/bin/kafka-console-consumer.sh",
        "--bootstrap-server", "localhost:9092",
        "--topic", topic, "--from-beginning",
        "--max-messages", str(expected), "--timeout-ms", "10000",
        "--property", "print.key=true", "--property", "key.separator=\t",
    ]
    completed = subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8")
    records: list[tuple[str, dict[str, Any]]] = []
    for line in completed.stdout.splitlines():
        if not line.strip():
            continue
        key, raw = line.split("\t", 1)
        records.append((key, json.loads(raw)))
    if len(records) != expected:
        raise AssertionError(f"{topic} has {len(records)} consumed records, expected {expected}")
    return records


def schema(name: str) -> Draft202012Validator:
    payload = json.loads((SCHEMA_DIR / name).read_text(encoding="utf-8"))
    return Draft202012Validator(payload, format_checker=FormatChecker())


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--suffix", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--container", default="lightning-kafka")
    args = parser.parse_args()

    topics = replay.topic_names(args.suffix)
    exports, metadata = replay.load_exports()
    source_hash = replay.verify_source()
    start, end = metadata["min_frame_time"], metadata["max_valid_end"]
    expected_items, counts = replay.build_items(exports, source_hash, start, end, args.run_id)
    event_records = consume(args.container, topics["events"], counts["observations"])
    prediction_records = consume(args.container, topics["predictions"], counts["predictions"])
    control_records = consume(args.container, topics["control"], 2)

    event_validator = schema("lightning-event.schema.json")
    prediction_validator = schema("risk-prediction-replay.schema.json")
    control_validator = schema("replay-control.schema.json")
    for _, record in event_records:
        event_validator.validate(record)
    for _, record in prediction_records:
        prediction_validator.validate(record)
    for _, record in control_records:
        control_validator.validate(record)

    begin = control_records[0][1]
    finish = control_records[1][1]
    if begin["message_type"] != "BEGIN" or finish["message_type"] != "END":
        raise AssertionError("control markers are not BEGIN followed by END")
    for marker in (begin, finish):
        if marker["run_id"] != args.run_id or marker["source_sha256"] != source_hash:
            raise AssertionError("control marker provenance mismatch")
        if marker.get("index_sha256") != metadata["index_sha256"]:
            raise AssertionError("control marker forecast provenance mismatch")
        if marker is begin and marker.get("freeze_id") != metadata["freeze_id"]:
            raise AssertionError("BEGIN freeze ID mismatch")
        if "freeze_id" in marker and marker["freeze_id"] != metadata["freeze_id"]:
            raise AssertionError("control marker freeze ID mismatch")
    if begin["observation_count"] != counts["observations"] or begin["prediction_count"] != counts["predictions"]:
        raise AssertionError("BEGIN counts do not match consumed counts")
    if finish["observation_count"] != counts["observations"] or finish["prediction_count"] != counts["predictions"]:
        raise AssertionError("END counts do not match consumed counts")

    expected_events = {record["event_id"]: record for _, record, _ in replay.iter_observation_records(source_hash, start, end, args.run_id)}
    seen_events: set[str] = set()
    for key, record in event_records:
        if key != record["event_id"] or record["event_id"] not in expected_events:
            raise AssertionError("unexpected observation key or event_id")
        if record["event_id"] in seen_events:
            raise AssertionError("duplicate observation event_id")
        seen_events.add(record["event_id"])
        expected = expected_events[record["event_id"]]
        for field in ("event_time", "source_row", "source_sha256", "data_version", "run_id", "row", "col", "cell_id", "current_ka", "in_grid"):
            if record.get(field) != expected.get(field):
                raise AssertionError(f"observation field mismatch for {field}")

    expected_predictions = {}
    for export in exports:
        key, record = replay.load_prediction_record(export, run_id=args.run_id, replay_index=0)
        expected_predictions[key] = (export, record)
    seen_predictions: set[str] = set()
    for key, record in prediction_records:
        if key not in expected_predictions or key in seen_predictions:
            raise AssertionError("unexpected or duplicate prediction key")
        seen_predictions.add(key)
        export, expected = expected_predictions[key]
        for field in ("product", "head", "event_time", "valid_start", "valid_end", "model_version", "data_version", "calibration_method", "calibration_parameter_sha256", "threshold", "artifact_frame_sha256", "frame_sha256", "sidecar_sha256", "freeze_id", "export_index_sha256", "source_export_stem", "is_mock"):
            if record.get(field) != expected.get(field):
                raise AssertionError(f"prediction field mismatch for {field}")
        for field in ("probability_grid", "conditional_count_grid", "conditional_peak_ka_grid"):
            if record[field] != expected[field]:
                raise AssertionError(f"prediction grid mismatch for {field} in {export.stem}")

    all_replay_ts = [datetime.fromisoformat(record["replay_ts"]) for _, record in event_records + prediction_records]
    begin_ts = datetime.fromisoformat(begin["replay_ts"])
    end_ts = datetime.fromisoformat(finish["replay_ts"])
    if any(timestamp < begin_ts or timestamp > end_ts for timestamp in all_replay_ts):
        raise AssertionError("record replay_ts falls outside BEGIN/END wall-clock interval")
    if len(seen_events) != counts["observations"] or len(seen_predictions) != counts["predictions"]:
        raise AssertionError("consumed record identity counts do not match preflight")
    report = {
        "verification": "passed",
        "run_id": args.run_id,
        "topics": topics,
        "counts": counts,
        "products": metadata["counts"],
        "source_sha256": source_hash,
        "index_sha256": metadata["index_sha256"],
        "freeze_id": metadata["freeze_id"],
        "begin_replay_ts": begin["replay_ts"],
        "end_replay_ts": finish["replay_ts"],
        "event_time_start": start.isoformat(timespec="seconds"),
        "event_time_end": end.isoformat(timespec="seconds"),
    }
    print(json.dumps(report, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
