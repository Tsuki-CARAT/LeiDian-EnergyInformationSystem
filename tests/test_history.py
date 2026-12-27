"""End-to-end SSE and conversation tests using only ephemeral publication fixtures."""

import asyncio
import hashlib
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_local_forecasts import PRODUCTS, bundle, publish_fixture, write  # noqa: F401

from agent import local_observations as local
from agent.data_provider import parse_time
from realtime import observations as obs
from realtime.replay_gateway import app, observation_replay_events
from scripts import verify_issue21

DAY = "2026-06-15"
URL = f"/api/replay?day={DAY}&speed=100"
VIEW = {"product": "1h_3h", "head": 2}


@pytest.fixture
def history(bundle, monkeypatch):  # noqa: F811
    monkeypatch.setattr(obs, "MANIFEST", local.MANIFEST)
    rows = [
        "time,in_grid,row,col,cell_id,current_ka,stroke_type",
        "2026-06-15 12:44:59.999,1,0,0,0,99,A",
        "2026-06-15 12:45:00.000,1,0,0,0,3,A",
        "2026-06-15 12:45:00.000,1,0,0,0,-5,A",
        "2026-06-15 12:59:59.999,1,64,70,4614,0,A",
        "2026-06-15 12:59:59.999,0,65,0,4615,300,A",
        "2026-06-15 13:00:00.000,1,0,1,1,-8,A",
        "2026-06-16 00:00:00.000,1,0,0,0,999,A",
        "2026-06-23 23:59:59.999,1,0,0,0,-2,A",
    ]
    raw = "\n".join(rows).encode()
    (bundle / local.POINTS).write_bytes(raw)
    hashes = json.loads(local.MANIFEST.read_bytes())
    hashes[local.POINTS] = hashlib.sha256(raw).hexdigest()
    local.MANIFEST.write_text(json.dumps(hashes))
    yield bundle
    obs.observation_provider.cache_clear()


@pytest.fixture
def client(history):
    with TestClient(app) as c:
        yield c


def receive(client, params=""):
    response = client.get(URL + params)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    return [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]


@pytest.mark.parametrize("product", PRODUCTS)
def test_day_including_partial_coverage(client, product):
    rows = receive(client, f"&product={product}&head=2")
    assert len(rows) == 97
    for i, row in enumerate(rows[:-1]):
        assert row["frame_index"] == i and row["progress"] == (i + 1) / 96
        assert not row["is_mock"] and row["status"] == "playing"
        obs_frame = row["observation"]
        assert obs_frame["forecast"] is None and "source_directory" not in obs_frame["source"]
        start = parse_time(row["frame_time"])
        assert start == datetime.fromisoformat(DAY + "T00:00:00+08:00") + timedelta(minutes=i * 15)
        assert all(
            start <= parse_time(e["event_time"]) < start + timedelta(minutes=15)
            for e in obs_frame["events"]
        )
        assert row["frame_time"] == obs_frame["frame_time"] != row["replay_ts"]
        if i in (51, 52):
            args = dict(time=row["frame_time"], product=product, head=2)
            assert row["forecast"] == client.get("/api/forecast", params=args).json()
            assert row["forecast"]["frame"]["lightning_points"] == []
            assert row["forecast"]["meta"]["product"] == product
            assert not row["clear_forecast"] and row["forecast_status"] == "available"
        else:
            assert row["forecast"] is None and row["clear_forecast"] and row["forecast_error"]
    end = rows[-1]
    assert end["status"] == "ended" and end["clear_observation"] and end["clear_forecast"]
    assert end["observation"] is end["forecast"] is end["current_frame"] is None
    f = rows[51]["observation"]
    assert f["summary"]["in_grid_count"] == 3 and f["summary"]["event_count"] == 4
    assert f["summary"]["positive_count"] == f["summary"]["negative_count"] == 1
    assert f["summary"]["max_abs_current_ka"] == 5
    assert f["grids"]["count"][0][0] == 2 and f["grids"]["count"][64][70] == 1
    peak = f["grids"]["max_abs_current_ka"]
    assert peak[0][0] == 5 and peak[64][70] == 0 and peak[0][1] is None


def test_followup_pins_window_until_explicit_current(client):
    first, second, *_ = receive(client, "&start=51")

    def ask(q, frame, previous=None, **view):
        result = client.post(
            "/api/chat",
            json=dict(
                message=q,
                current_frame=frame,
                context=previous["context"] if previous else {},
                replay=dict(VIEW, **view),
            ),
        )
        assert result.status_code == 200
        return result.json()

    at, later = first["frame_time"], second["frame_time"]
    chosen = ask("当前帧走廊实况", at, line_id="FDR-91")
    assert chosen["trace"][0]["args"]["line_id"] == "FDR-91"
    override = ask("当前帧 FDR-92 走廊实况", at, chosen, line_id="FDR-91")
    assert override["trace"][0]["args"]["line_id"] == "FDR-92"
    original = ask("当前帧全域落雷", at)
    scoped = ask("那 FDR-91 呢？", later, original)
    assert scoped["trace"][0]["result"]["data"]["total_strokes"] == 3
    for key in ("start_time", "end_time"):
        assert original["context"][key] == scoped["context"][key]
    moved = ask("那当前帧呢？", later, scoped)
    assert moved["trace"][0]["result"]["data"]["total_strokes"] == 0
    assert moved["context"]["start_time"] == scoped["context"]["end_time"]
    stopped = ask("当前落雷", None, moved)
    assert stopped["outcome"] == "clarify" and not stopped["trace"]
    risk = ask("当前风险如何", at, line_id="FDR-91")
    assert risk["trace"][0]["args"]["forecast"] == VIEW
    switched = ask("那 FDR-92 呢？", later, risk, product="3h_8")
    assert switched["context"]["time"] == risk["context"]["time"]
    assert switched["trace"][0]["args"]["forecast"] == VIEW
    now = ask("这一帧呢？", later, switched, product="3h_8")
    assert now["context"]["product"] == "3h_8" and now["context"]["line_id"] == "FDR-92"
    assert now["context"]["time"] == "2026-06-15T13:00:00+08:00"
    bad = client.post(
        "/api/chat",
        json=dict(
            message="当前格点概率", current_frame=at, replay=dict(VIEW, sidecar_sha256="0" * 64)
        ),
    )
    assert bad.status_code == 503 and "版本" in bad.json()["error"]


@pytest.mark.parametrize(
    "bad",
    [
        "head=1",
        "product=1h_24",
        "product=1h_3h&head=3",
        "product=3h_8&head=9",
        "product=bad&head=1",
        "day=2026-06-24",
        "day=2026-06-15x",
        "start=96",
        "speed=nan",
    ],
)
def test_reject_invalid_request(client, bad):
    response = client.get("/api/replay?" + bad)
    assert response.status_code == 422 and response.json()["error"]


def test_no_prediction_still_streams_and_no_local_fallback(client, monkeypatch):
    monkeypatch.delenv("LIGHTNING_FORECAST_DIR")
    frame, end = receive(client, "&start=95")
    assert frame["forecast"] is None and frame["forecast_error"] and end["status"] == "ended"
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "mock")
    assert client.get(URL).status_code == 422


@pytest.mark.asyncio
async def test_concurrent_clients_loop_source_change_and_reconnect(history):
    class Client:
        disconnected = False

        async def is_disconnected(self):
            return self.disconnected

    def open_stream(c, start):
        return observation_replay_events(c, obs.observation_provider(), DAY, start, 100, True, VIEW)

    async def read(stream):
        return json.loads((await anext(stream))["data"])

    c = Client()
    a, b = open_stream(c, 95), open_stream(Client(), 51)
    last, first = await asyncio.gather(read(a), read(b))
    assert last["frame_index"] == 95 and first["forecast"]
    (history / "1h_3h-1.frame.json").write_text("{}")
    new, gap = await asyncio.gather(read(a), read(b))
    assert new["frame_index"] == 0 and not new["observation"]["events"]
    assert gap["forecast"] is None and gap["clear_forecast"]
    assert gap["observation"]["summary"]["in_grid_count"] == 1
    c.disconnected = True
    with pytest.raises(StopAsyncIteration):
        await anext(a)
    path = history / local.POINTS
    original = path.read_bytes()
    path.write_bytes(original + b"changed")
    terminal = await read(b)
    assert terminal["status"] == "source_changed" and terminal["clear_forecast"]
    with pytest.raises(StopAsyncIteration):
        await anext(b)
    path.write_bytes(original)
    resumed = open_stream(Client(), 51)
    assert (await read(resumed))["forecast"] == first["forecast"]
    await resumed.aclose()


def test_synthetic_full_day_and_strict_coverage(history, monkeypatch):
    """Exercise the frozen wire format, without writing synthetic evidence to real results."""
    monkeypatch.setattr(verify_issue21, "ROOT", history)
    entries = [publish_fixture(history, "1h_3h", 2, 22 * 96 + i) for i in range(96)]
    index = history / "index.json"
    write(index, dict(schema_version="m6-index-1", entries=entries))
    verify_issue21.verify("2026-06-23", "1h_3h", 2, require_frozen=True)
    log = json.loads((history / "results/replay_2026-06-23_1h_3h_2.json").read_bytes())
    assert len(log) == 96 and all(row["stage"] == "frozen" for row in log)
    write(index, dict(schema_version="m6-index-1", entries=entries[:-1]))
    with pytest.raises(SystemExit, match="95/96"):
        verify_issue21.verify("2026-06-23", "1h_3h", 2, require_frozen=True)
