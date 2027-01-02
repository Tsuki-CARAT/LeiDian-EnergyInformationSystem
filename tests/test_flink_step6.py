"""Unit tests for step-6 completion and replay acceptance, without Kafka access."""

import hashlib
from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from realtime.flink_job.step6_scenarios import (
    START,
    assemble,
    logical,
    prepare_events,
    verify_source,
)

SHA = "a" * 64


def complete_empty_day():
    start = datetime.fromisoformat(START)
    rows = []
    for i in range(96):
        rows.append(
            dict(
                key=f"r/complete/{i}",
                type="WINDOW_COMPLETE",
                run_id="r",
                window_index=i,
                window_start=(start + timedelta(minutes=15 * i)).isoformat(),
                window_end=(start + timedelta(minutes=15 * (i + 1))).isoformat(),
                data_version="csv-v2-202606",
                source_sha256=SHA,
                window_complete=True,
                nonempty_cells=0,
                event_count=0,
                cells_sha256=hashlib.sha256(b"").hexdigest(),
                grid_rows=65,
                grid_cols=71,
                zero_cell_count=4615,
                zero_cell_peak="null",
            )
        )
    rows.append(dict(key="r/run-complete", type="RUN_COMPLETE", run_id="r", windows=96))
    return rows


def test_completed_empty_day_is_zero_count_null_peak():
    dense, _ = assemble(complete_empty_day(), SHA)
    assert len(dense) == 443040
    assert set(dense.values()) == {(0, None)}


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_marker",
        "missing_run",
        "bad_hash",
        "bad_count",
        "wrong_source",
        "wrong_run",
        "wrong_bounds",
        "incomplete",
        "wrong_grid",
    ],
)
def test_completion_rejects_invalid_evidence(mutation):
    rows = complete_empty_day()
    if mutation == "missing_marker":
        rows.pop(0)
    elif mutation == "missing_run":
        rows.pop()
    else:
        key, value = {
            "bad_hash": ("cells_sha256", "0" * 64),
            "bad_count": ("nonempty_cells", 1),
            "wrong_source": ("source_sha256", "b" * 64),
            "wrong_run": ("run_id", "other"),
            "wrong_bounds": ("window_end", START),
            "incomplete": ("window_complete", False),
            "wrong_grid": ("grid_rows", 64),
        }[mutation]
        rows[0][key] = value
    with pytest.raises(ValueError):
        assemble(rows, SHA)


def test_missing_sparse_cell_cannot_turn_into_zero():
    rows = complete_empty_day()
    rows[0].update(nonempty_cells=1, event_count=2, zero_cell_count=4614)
    with pytest.raises(ValueError):
        assemble(rows, SHA)


def test_identical_at_least_once_output_is_idempotent():
    rows = complete_empty_day()
    assert logical(rows + deepcopy(rows)) == rows


def test_conflicting_output_key_fails_closed():
    row = complete_empty_day()[0]
    with pytest.raises(AssertionError):
        logical([row, dict(row, event_count=1)])


def test_authentic_day_and_within_tolerance_disorder():
    sha = verify_source()
    events, first, second, pair = prepare_events(sha, "unit-step6")
    assert len(events) == 12168 and len(first) == 1971
    assert sum(r["in_grid"] for r in events) == 12076
    assert len(first) + len(second) == len(events)
    assert {r["event_id"] for r in first + second} == {r["event_id"] for r in events}
    by_id = {r["event_id"]: r for r in events}
    assert (
        0
        < (
            datetime.fromisoformat(by_id[pair[1]]["event_time"])
            - datetime.fromisoformat(by_id[pair[0]]["event_time"])
        ).total_seconds()
        < 5
    )


def test_expired_topic_prefix_fails_closed(monkeypatch):
    from realtime.flink_job import step6_scenarios as scenarios

    monkeypatch.setattr(scenarios, "offset", lambda topic, when="latest": 7)
    with pytest.raises(ValueError, match="Expired Kafka prefix"):
        scenarios.consume("lightning-audit-step6-unit")


@pytest.mark.parametrize(
    "topic", ["lightning-events", "risk-predictions", "lightning-windows", "cpw-events"]
)
def test_publisher_rejects_protected_topics(topic):
    from realtime.flink_job.step6_scenarios import publish

    with pytest.raises(ValueError, match="isolated step6"):
        publish(topic, [])


def test_step6_json_schema_is_valid():
    import json
    from pathlib import Path

    from jsonschema import Draft202012Validator

    path = (
        Path(__file__).resolve().parents[1]
        / "realtime/kafka-flink/schemas/lightning-window-step6.schema.json"
    )
    Draft202012Validator.check_schema(json.loads(path.read_text(encoding="utf-8-sig")))


def test_unknown_output_record_rejected():
    rows = complete_empty_day()
    rows.append(dict(key="r/unknown", type="UNKNOWN", run_id="r"))
    with pytest.raises(ValueError, match="Unknown window record"):
        assemble(rows, SHA)


def test_wrong_marker_key_rejected():
    rows = complete_empty_day()
    rows[0]["key"] = "r/complete/99"
    with pytest.raises(ValueError, match="Invalid marker key"):
        assemble(rows, SHA)
