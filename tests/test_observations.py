import hashlib
import json

from fastapi.testclient import TestClient

import realtime.observations as observations_module
from realtime.observations import CsvObservationProvider, observation_provider
from realtime.replay_gateway import app


HEADER = "time,lon,lat,x_m,y_m,current_ka,stroke_type,row,col,cell_id,in_grid\n"


def write_source(tmp_path):
    data = tmp_path / "02_原始数据"
    data.mkdir()
    (data / "lightning_points_202606.csv").write_text(
        HEADER
        + "2026-06-01 08:01:02.000,0,0,0,0,12.5,主放电,2,3,145,1\n"
        + "2026-06-01 08:14:59.000,0,0,0,0,-4.0,后续第1次回击,2,3,145,1\n"
        + "2026-06-01 08:15:00.000,0,0,0,0,6.0,单次回击,2,4,146,1\n",
        encoding="utf-8",
    )
    return data


def write_manifest(tmp_path, data_dir):
    raw = (data_dir / "lightning_points_202606.csv").read_bytes()
    digest = hashlib.sha256(raw.replace(bytes([13, 10]), bytes([10]))).hexdigest()
    manifest = tmp_path / "csv_v2_sha256.json"
    manifest.write_text(json.dumps({"lightning_points_202606.csv": digest}), encoding="utf-8")
    return manifest


def test_csv_provider_keeps_event_fields_and_15_minute_windows(tmp_path):
    provider = CsvObservationProvider(data_dir=write_source(tmp_path))
    assert provider.frame_count == 2
    frame = provider.day_frame("2026-06-01", 32)
    assert frame["summary"]["event_count"] == 2
    assert frame["summary"]["max_abs_current_ka"] == 12.5
    assert frame["summary"]["positive_count"] == 1
    assert frame["summary"]["negative_count"] == 1
    assert frame["summary"]["polarity_available"] is True
    assert frame["events"][0]["cell_id"] == 145
    next_frame = provider.day_frame("2026-06-01", 33)
    assert next_frame["summary"]["event_count"] == 1


def test_observation_capabilities_and_sse_are_separate_from_forecast(tmp_path, monkeypatch):
    data_dir = write_source(tmp_path)
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(data_dir))
    monkeypatch.setattr(observations_module, "MANIFEST", write_manifest(tmp_path, data_dir))
    observation_provider.cache_clear()
    try:
        with TestClient(app) as client:
            capabilities = client.get("/api/observations/capabilities")
            assert capabilities.status_code == 200
            assert capabilities.json()["data"]["kind"] == "csv_historical_observation"
            response = client.get("/api/observations/replay?day=2026-06-01&start=32&speed=100&loop=0")
        assert response.status_code == 200
        lines = response.text.splitlines()
        records = [json.loads(line[6:]) for line in lines if line.startswith("data: ")]
        assert records[0]["mode"] == "observation_replay"
        assert records[0]["is_mock"] is False
        assert "observation" in records[0] and "forecast" in records[0]["observation"]
        assert records[-1]["status"] == "ended"
    finally:
        observation_provider.cache_clear()
