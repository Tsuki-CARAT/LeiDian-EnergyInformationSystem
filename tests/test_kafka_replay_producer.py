from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from realtime import kafka_replay_producer as replay  # noqa: E402


def test_all_frozen_export_products_are_indexed_and_hash_verified() -> None:
    exports, metadata = replay.load_exports()
    assert len(exports) == 68
    assert metadata["counts"] == {"1h_24": 48, "3h_8": 16, "1h_3h": 4}
    assert metadata["index_sha256"] == replay.sha256_file(replay.INDEX_PATH)
    assert metadata["freeze_id"] == "00ba739b0e51ef756f8010eb85082fa6dfe7f3f9105c09941d524d2a80212acc"


def test_prediction_replay_record_keeps_real_artifact_provenance() -> None:
    exports, _ = replay.load_exports(("1h_3h",))
    key, record = replay.load_prediction_record(exports[0], run_id="test-replay", replay_index=0)
    assert key.startswith("1h_3h/1/2026-06-21T21:30:00")
    assert record["is_mock"] is False
    assert record["data_version"] == "csv-v2-202606"
    assert len(record["probability_grid"]) == 4615
    assert len(record["conditional_count_grid"]) == 4615
    assert len(record["conditional_peak_ka_grid"]) == 4615
    assert record["sidecar_sha256"] == exports[0].sidecar_sha256
    assert record["export_index_sha256"] == replay.sha256_file(replay.INDEX_PATH)
    assert record["replay_ts"] is None


def test_observation_and_prediction_items_share_one_ordered_replay_clock() -> None:
    exports, metadata = replay.load_exports(("1h_3h",))
    source_hash = replay.verify_source()
    items, counts = replay.build_items(
        exports,
        source_hash,
        metadata["min_frame_time"],
        metadata["max_valid_end"],
        "test-replay",
    )
    assert counts["predictions"] == 4
    assert counts["observations"] > 0
    assert [item.event_time for item in items] == sorted(item.event_time for item in items)
    assert sum(item.kind == "prediction" for item in items) == 4


def test_replay_prediction_schema_accepts_verified_record() -> None:
    schema = json.loads(
        (ROOT / "realtime/kafka-flink/schemas/risk-prediction-replay.schema.json").read_text(encoding="utf-8")
    )
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    exports, _ = replay.load_exports(("3h_8",))
    _, record = replay.load_prediction_record(exports[0], run_id="test-replay", replay_index=0)
    record["replay_ts"] = datetime.now(replay.LOCAL_TZ).isoformat(timespec="milliseconds")
    validator.validate(record)
