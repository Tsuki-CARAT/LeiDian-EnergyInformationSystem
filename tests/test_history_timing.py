"""Check the history stream's scheduling separately from browser paint timing."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call

import pytest

from realtime import replay_gateway as gateway

VIEW = {"product": "1h_3h", "head": 2}


@pytest.fixture
def clock(monkeypatch):
    # Keep the event loop's real clock and other coroutines untouched.
    timer = SimpleNamespace(sleep=AsyncMock(), to_thread=asyncio.to_thread)
    monkeypatch.setattr(gateway, "asyncio", timer)
    return timer


@pytest.fixture
def source(monkeypatch):
    def assemble(source, day, index, selection):
        source.check_snapshot()
        return {"frame_time": f"{day}T23:{(index - 92) * 15}:00+08:00"}, {}

    monkeypatch.setattr(gateway, "assemble", assemble)
    return Mock()


def stream(client, source, start=95, speed=1, selection=VIEW):
    return gateway.observation_replay_events(
        client, source, "2026-06-15", start, speed, False, selection
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("start,speed", [(94, 0.5), (95, 1), (95, 4), (94, 100)])
async def test_last_frame_gets_one_full_interval(clock, source, start, speed):
    client = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    events = stream(client, source, start, speed)
    for expected in range(start, 96):
        frame = await anext(events)
        assert frame["event"] == "frame" and json.loads(frame["data"])["frame_index"] == expected
        assert clock.sleep.await_count == expected - start
    terminal = await anext(events)
    assert clock.sleep.await_args_list == [call(0.8 / speed)] * (96 - start)
    data = json.loads(terminal["data"])
    assert terminal["event"] == "end" and data["status"] == "ended"
    assert data["clear_observation"] and data["clear_forecast"]
    with pytest.raises(StopAsyncIteration):
        await anext(events)


@pytest.mark.asyncio
async def test_disconnect_during_last_interval_sends_no_end(clock, source):
    client = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    events = stream(client, source)
    assert (await anext(events))["event"] == "frame"
    clock.sleep.side_effect = lambda delay: setattr(client.is_disconnected, "return_value", True)
    with pytest.raises(StopAsyncIteration):
        await anext(events)


@pytest.mark.asyncio
async def test_snapshot_change_before_end_still_invalidates_stream(clock, source):
    client = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    events = stream(client, source)
    assert (await anext(events))["event"] == "frame"
    source.check_snapshot.side_effect = gateway.ObservationDataError("观测源已变更")
    terminal = await anext(events)
    data = json.loads(terminal["data"])
    assert terminal["event"] == "end" and data["status"] == "source_changed"
    assert data["clear_observation"] and data["clear_forecast"]


@pytest.mark.asyncio
async def test_observation_only_stream_still_ends_immediately(clock, source):
    client = SimpleNamespace(is_disconnected=AsyncMock(return_value=False))
    events = stream(client, source, selection=None)
    assert (await anext(events))["event"] == "frame"
    assert (await anext(events))["event"] == "end"
    clock.sleep.assert_not_awaited()
