"""Step-7 gateway contract tests using saved evidence and frozen local artifacts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from realtime.kafka_gateway import (
    FixtureTopicReader,
    GatewayConfig,
    GatewayError,
    GatewayState,
    assemble_windows,
    create_app,
    validate_prediction,
)
from realtime.kafka_producer import load_prediction_frame

ROOT = Path(__file__).resolve().parents[1]
WINDOW_EVIDENCE = ROOT / "results/realtime_step6_report_output.jsonl"


@pytest.fixture
def fixture_topics(tmp_path):
    window_path = tmp_path / "windows.jsonl"
    window_path.write_bytes(WINDOW_EVIDENCE.read_bytes())
    prediction_key, prediction = load_prediction_frame()
    prediction = dict(prediction, key=prediction_key)
    prediction_path = tmp_path / "prediction.jsonl"
    prediction_path.write_text(
        json.dumps(prediction, separators=(",", ":")) + "\n", encoding="utf-8"
    )
    return {"windows": window_path, "predictions": prediction_path}


def gateway_state(fixture_topics, verify_local=False):
    config = GatewayConfig(
        window_topic="windows",
        prediction_topic="predictions",
        verify_local_prediction=verify_local,
    )
    return GatewayState(config, FixtureTopicReader(fixture_topics))


def test_real_step6_evidence_becomes_ready(fixture_topics):
    state = gateway_state(fixture_topics)
    snapshot = state.refresh(force=True)
    assert snapshot["status"] == "ready"
    assert snapshot["window_count"] == 96
    assert snapshot["run_id"] == "step6-real-recovery-20261229175029"
    assert snapshot["prediction"]["is_mock"] is False
    frame = state.public_frame(95)
    assert len(frame["count_grid"]) == 4615
    assert len(frame["peak_grid"]) == 4615
    assert frame["window_end"] == "2026-06-16T00:00:00+08:00"
    assert sum(frame["count_grid"]) == 2


def test_prediction_is_compared_to_frozen_artifact(fixture_topics):
    state = gateway_state(fixture_topics, verify_local=True)
    assert state.refresh(force=True)["status"] == "ready"


def test_missing_completion_marker_clears_old_frames(fixture_topics):
    rows = WINDOW_EVIDENCE.read_text(encoding="utf-8").splitlines()
    bad_path = Path(fixture_topics["windows"])
    bad_path.write_text("\n".join(rows[:-1]) + "\n", encoding="utf-8")
    state = gateway_state(fixture_topics)
    snapshot = state.refresh(force=True)
    assert snapshot["status"] == "unavailable"
    assert snapshot["frames"] == []
    assert "complete" in snapshot["reason"].lower()


def test_invalid_prediction_clears_stream(fixture_topics):
    prediction_path = Path(fixture_topics["predictions"])
    record = json.loads(prediction_path.read_text(encoding="utf-8"))
    record["is_mock"] = True
    prediction_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    state = gateway_state(fixture_topics)
    assert state.refresh(force=True)["status"] == "unavailable"
    assert state.public_snapshot()["frames"] == []


def test_assembler_rejects_wrong_source(fixture_topics):
    rows = [json.loads(line) for line in WINDOW_EVIDENCE.read_text(encoding="utf-8").splitlines()]
    rows[0]["source_sha256"] = "0" * 64
    with pytest.raises(GatewayError, match="source identity"):
        assemble_windows(rows, GatewayConfig(window_topic="windows"))


def test_prediction_schema_rejects_nonfinite_grid(fixture_topics):
    prediction_key, prediction = load_prediction_frame()
    prediction = dict(prediction, key=prediction_key)
    prediction["probability_grid"] = list(prediction["probability_grid"])
    prediction["probability_grid"][0] = float("nan")
    with pytest.raises(GatewayError, match="Invalid prediction grid"):
        validate_prediction(
            prediction, GatewayConfig(window_topic="windows", verify_local_prediction=False)
        )


def test_health_and_snapshot_routes(fixture_topics):
    from fastapi.testclient import TestClient

    state = gateway_state(fixture_topics)
    client = TestClient(create_app(state))
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    response = client.get("/snapshot")
    assert response.status_code == 200
    assert response.json()["window_count"] == 96
    response = client.get("/frame/0")
    assert response.status_code == 200
    assert len(response.json()["count_grid"]) == 4615
    response = client.get("/prediction")
    assert response.status_code == 200
    assert len(response.json()["probability_grid"]) == 4615


def test_reader_failure_clears_previous_ready_frames(fixture_topics):
    class BrokenReader(FixtureTopicReader):
        broken = False

        def read(self, topic):
            if self.broken:
                raise GatewayError("simulated Kafka disconnect")
            return super().read(topic)

    reader = BrokenReader(fixture_topics)
    state = GatewayState(GatewayConfig(window_topic="windows", prediction_topic="predictions"), reader)
    assert state.refresh(force=True)["status"] == "ready"
    reader.broken = True
    snapshot = state.refresh(force=True)
    assert snapshot["status"] == "unavailable"
    assert snapshot["frames"] == []
    assert "disconnect" in snapshot["reason"]
