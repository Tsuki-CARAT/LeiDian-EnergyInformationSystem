"""Synthetic cases only. No private data required."""

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from realtime.observations import CsvObservationProvider
from realtime.replay_gateway import app, observation_replay_events


def test_bad_day_corrupt_csv_and_no_mock(monkeypatch, tmp_path):
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("LIGHTNING_DATA_SOURCE", raising=False)
    with TestClient(app) as c:
        r = c.get("/api/replay?day=2026-06-15")
        assert r.status_code == 422 and "local" in r.json()["error"]
        assert c.get("/api/dashboard/catalog").status_code == 503
        assert c.get("/api/dashboard/day?day=2026-06-15").status_code == 503
        monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "local")
        for q, code in [
            ("day=2026-06-15", 503),
            ("day=2026-06-16&head=3", 422),
            ("day=2026-06-31&product=1h_3h&head=3", 422),
            ("day=2026-06-15&start=96", 422),
        ]:
            r = c.get("/api/replay?" + q)
            assert r.status_code == code and r.json()["error"] and "frame" not in r.json()
        (tmp_path / "lightning_points_202606.csv").write_text("mock", encoding="utf8")
        assert c.get("/api/replay?day=2026-06-15").status_code == 503
        assert c.get("/api/dashboard/day?day=2026-06-15").status_code == 503


def source_for_day(tmp_path):
    rows = ["time,lon,lat,x_m,y_m,current_ka,stroke_type,row,col,cell_id,in_grid"]
    for ka in (10, -22, 0):
        rows.append(f"2026-06-15 08:01:02.019,0,0,0,0,{ka},主放电,0,17,17,1")
    (tmp_path / "lightning_points_202606.csv").write_text("\n".join(rows), encoding="utf8")
    return CsvObservationProvider(data_dir=tmp_path)


def test_polarity(tmp_path, monkeypatch):
    source = source_for_day(tmp_path)
    window = source.day_frame("2026-06-15", 32)
    assert {e["cell_id"] for e in window["events"]} == {17}
    stats = window["summary"]
    assert [
        stats[k]
        for k in (
            "positive_count",
            "negative_count",
            "zero_current_count",
            "in_grid_count",
            "max_abs_current_ka",
        )
    ] == [1, 1, 1, 3, 22]
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "local")
    monkeypatch.setattr("realtime.dashboard.observation_provider", lambda: source)
    with TestClient(app) as client:
        assert client.get("/api/dashboard/day?day=2026-06-31").status_code >= 400
        frames = client.get("/api/dashboard/day?day=2026-06-15").json()["frames"]
        assert len(frames) == 96 and frames[31] == [] and frames[33] == []
        assert sorted(frames[32]) == [[17, k, "08:01:02.019"] for k in (-22, 0, 10)]


@pytest.mark.asyncio
async def test_stream_cursor_disconnect_and_corruption(tmp_path, monkeypatch):
    source = source_for_day(tmp_path)
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "local")
    monkeypatch.setenv("LIGHTNING_FORECAST_DIR", str(tmp_path))

    class Request:
        n = 0

        async def is_disconnected(self):
            self.n += 1
            return self.n > 2

    (tmp_path / "index.json").write_text("{", encoding="utf8")

    async def read_two(start, loop):
        return [
            json.loads(r["data"])
            async for r in observation_replay_events(
                Request(), source, "2026-06-15", start, 100, loop, {"product": "1h_3h", "head": 1}
            )
        ]

    a, b = await asyncio.gather(read_two(95, True), read_two(31, False))
    assert [r["frame_index"] for r in a] == [95, 0]
    assert [r["frame_index"] for r in b] == [31, 32]
    assert all(
        r["forecast"] is None
        and r["clear_forecast"]
        and r["forecast_status"] == "unavailable"
        and "索引" in r["forecast_error"]
        for r in a + b
    )
    assert (await read_two(95, False))[-1]["status"] == "ended"
