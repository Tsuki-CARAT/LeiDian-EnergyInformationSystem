"""Exercise active SSE connections with synthetic CSVs only."""

import asyncio
import hashlib
import json
import threading

import pytest
from starlette.requests import Request

import realtime.observations as obs
import realtime.replay_gateway as gateway


@pytest.fixture
def files(tmp_path, monkeypatch):
    path = tmp_path / obs.CsvObservationProvider.filename
    manifest = tmp_path / "versions.json"
    raw = (
        "time,current_ka,stroke_type,row,col,cell_id,in_grid\n"
        "2026-06-01 00:01:00,7,A,0,0,0,1\n"
        "2026-06-01 23:59:00,-3,B,0,1,1,1\n"
        "2026-06-02 00:00:00,99,C,0,2,2,1\n"
    ).encode()
    path.write_bytes(raw)
    manifest.write_text(json.dumps({path.name: hashlib.sha256(raw).hexdigest()}))
    monkeypatch.setattr(obs, "MANIFEST", manifest)
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(tmp_path))
    yield path, manifest
    obs.observation_provider.cache_clear()


class Client:
    disconnected = False

    async def is_disconnected(self):
        return self.disconnected


def stream(client, source, start=0):
    return gateway.observation_replay_events(client, source, "2026-06-01", start, 100, True)


@pytest.mark.asyncio
@pytest.mark.parametrize("target", [0, 1], ids=["csv", "manifest"])
@pytest.mark.parametrize("delete", [True, False], ids=["delete", "modify"])
async def test_invalidate_before_sending_another_frame(files, target, delete):
    path = files[target]
    old = path.read_bytes()
    events = stream(Client(), obs.observation_provider(), 95)
    assert (await anext(events))["event"] == "frame"
    if delete:
        path.unlink()
    else:
        path.write_bytes(old + b"invalid")
    terminal = await anext(events)
    assert terminal["event"] == "end"
    data = json.loads(terminal["data"])
    assert data["status"] == "source_changed"
    assert data["clear_observation"] and data["observation"] is None
    with pytest.raises(StopAsyncIteration):
        await anext(events)
    with pytest.raises(obs.ObservationDataError):
        obs.observation_provider()
    path.write_bytes(old)
    resumed = stream(Client(), obs.observation_provider())
    assert (await anext(resumed))["event"] == "frame"
    await resumed.aclose()


@pytest.mark.asyncio
async def test_repeat_same_day_and_disconnect_without_rescanning_csv(files, monkeypatch):
    client = Client()
    events = stream(client, obs.observation_provider(), 95)
    monkeypatch.setattr(obs, "_normalized_sha256", lambda _: pytest.fail("CSV rescanned"))
    last, first = [json.loads((await anext(events))["data"]) for _ in range(2)]
    assert [last["frame_index"], first["frame_index"]] == [95, 0]
    assert first["observation"]["events"][0]["current_ka"] == 7
    client.disconnected = True
    with pytest.raises(StopAsyncIteration):
        await anext(events)


@pytest.mark.asyncio
async def test_concurrent_open_does_not_block_active_stream_or_tools(files, monkeypatch):
    live = stream(Client(), obs.observation_provider())
    await anext(live)
    obs.observation_provider.cache_clear()
    original = obs.CsvObservationProvider._load
    entered, release = threading.Event(), threading.Event()
    loads = []

    def slow_load(self):
        loads.append(threading.get_ident())
        entered.set()
        assert release.wait(5)
        original(self)

    monkeypatch.setattr(obs.CsvObservationProvider, "_load", slow_load)

    async def connect():
        return await gateway.observations_replay(Request({"type": "http"}), "2026-06-01", 1, 0, 0)

    tasks = [asyncio.create_task(connect()) for _ in range(2)]
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        assert threading.get_ident() not in loads
        assert (await asyncio.wait_for(anext(live), 2))["event"] == "frame"
        assert (await asyncio.to_thread(gateway.schemas))["tools"]
    finally:
        release.set()
        await live.aclose()
        responses = await asyncio.gather(*tasks)
    assert all(response.status_code == 200 for response in responses)
    assert len(loads) == 1
