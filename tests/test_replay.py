import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator, FormatChecker

from agent.data_provider import ROOT, SAMPLE, SCHEMA, provider, read_json
from realtime.replay_gateway import app, replay_events


def test_full_day_and_exact_original():
    p = provider()
    assert p.frame(32) == read_json(ROOT / SAMPLE)
    frames = [p.frame(i)["frame_time"] for i in range(96)]
    assert all(
        datetime.fromisoformat(b.replace("Z", "+00:00"))
        - datetime.fromisoformat(a.replace("Z", "+00:00"))
        == timedelta(minutes=15)
        for a, b in zip(frames, frames[1:])
    )
    p.frame(32)["probability_grid"][0][0] = 9
    assert p.frame(32) == read_json(ROOT / SAMPLE)


def test_stream_end_and_alignment():
    with TestClient(app) as client:
        r = client.get("/api/replay?start=94&loop=0&speed=100")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    lines = r.text.splitlines()
    assert [x for x in lines if x.startswith("event:")] == [
        "event: frame",
        "event: frame",
        "event: end",
    ]
    records = [json.loads(x[6:]) for x in lines if x.startswith("data: ")]
    assert [x["frame_index"] for x in records] == [94, 95, 95]
    check = Draft202012Validator(read_json(ROOT / SCHEMA), format_checker=FormatChecker())
    for x in records[:2]:
        assert x["mode"] == "replay" and x["status"] == "playing" and x["is_mock"]
        assert x["frame_time"] == x["frame"]["frame_time"] != x["replay_ts"]
        check.validate(x["frame"])
        frame = datetime.fromisoformat(x["frame_time"].replace("Z", "+00:00"))
        event = datetime.fromisoformat(
            x["frame"]["lightning_points"][0]["event_time"].replace("Z", "+00:00")
        )
        assert event - frame == timedelta(minutes=4)
    assert records[-1]["status"] == "ended" and records[-1]["progress"] == 1


@pytest.mark.asyncio
async def test_loop_and_disconnect():
    class Request:
        tries = 0

        async def is_disconnected(self):
            self.tries += 1
            return self.tries > 2

    events = [
        json.loads(evt["data"]) async for evt in replay_events(Request(), provider(), 95, 100, True)
    ]
    assert [e["frame_index"] for e in events] == [95, 0]


def test_api():
    with TestClient(app) as c:
        assert c.get("/").status_code == 200
        assert len(c.get("/api/tools").json()["tools"]) == 7
        assert c.get("/api/capabilities").json()["data"]["registered_products"] == ["1h_24"]
        assert not c.post("/api/tools/query_grid_probability", json={"time": "bad"}).json()["ok"]
        assert not c.post("/api/tools/bad", json={}).json()["ok"]
        assert c.get("/api/tools/query_lightning").status_code == 200
        for bad in ["speed=0", "speed=nan", "loop=2", "start=-1", "start=96"]:
            r = c.get("/api/replay?" + bad)
            assert r.status_code == 422 and r.json()["error"]
        c1 = c.post("/api/chat", json={"message": "MOCK-LINE-001 风险"}).json()
        c2 = c.post(
            "/api/chat", json={"message": "2026-06-01 08:00", "context": c1["context"]}
        ).json()
        assert c2["ok"] and c2["trace"][0]["tool"] == "assess_line_risk"
        assert c.post("/api/chat", json={"message": "能力", "max_iterations": 0}).status_code == 422
