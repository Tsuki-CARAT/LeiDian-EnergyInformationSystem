from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from realtime import kafka_producer as producer  # noqa: E402


def test_june_15_preflight_matches_audited_source() -> None:
    digest = producer.verify_source()
    assert len(digest) == 64
    assert producer.validate_day(digest, date(2026, 6, 15)) == (12168, 12076)


def test_event_id_is_stable_and_source_row_based() -> None:
    digest = "a" * 64
    first = list(producer.iter_events(digest, date(2026, 6, 15), "run-a"))[:1]
    second = list(producer.iter_events(digest, date(2026, 6, 15), "run-b"))[:1]
    assert first[0][0] == second[0][0]
    assert first[0][1]["event_id"] == first[0][0]
    assert first[0][1]["run_id"] == "run-a"
    assert first[0][1]["in_grid"] is True


def test_frozen_prediction_frame_is_hash_verified_and_full_grid() -> None:
    key, record = producer.load_prediction_frame()
    assert key.startswith("1h_3h/1/2026-06-15T12:00:00")
    assert record["is_mock"] is False
    assert record["grid_rows"] * record["grid_cols"] == 4615
    for field in ("probability_grid", "conditional_count_grid", "conditional_peak_ka_grid"):
        assert len(record[field]) == 4615
    assert len(record["frame_sha256"]) == len(record["sidecar_sha256"]) == 64
    assert len(record["artifact_frame_sha256"]) == 64


def test_schemas_are_valid_json_and_disallow_unknown_fields() -> None:
    for schema in (
        "lightning-event.schema.json",
        "risk-prediction-frame.schema.json",
        "lightning-window-cell.schema.json",
    ):
        payload = json.loads((ROOT / "realtime/kafka-flink/schemas" / schema).read_text(encoding="utf-8"))
        assert payload["additionalProperties"] is False
        Draft202012Validator.check_schema(payload)


def test_wire_records_pass_schemas_including_out_of_grid_coordinates() -> None:
    event_schema = json.loads((ROOT / "realtime/kafka-flink/schemas/lightning-event.schema.json").read_text(encoding="utf-8"))
    risk_schema = json.loads((ROOT / "realtime/kafka-flink/schemas/risk-prediction-frame.schema.json").read_text(encoding="utf-8"))
    digest = producer.verify_source()
    events = list(producer.iter_events(digest, date(2026, 6, 15), "test-schema"))
    outside = next(item for item in producer.iter_events(digest, date(2026, 6, 1), "test-schema") if not item[1]["in_grid"])
    Draft202012Validator(event_schema).validate(outside[1])
    Draft202012Validator(event_schema).validate(events[0][1])
    _, prediction = producer.load_prediction_frame()
    Draft202012Validator(risk_schema).validate(prediction)
