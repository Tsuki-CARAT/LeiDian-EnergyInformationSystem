"""End-to-end SSE and conversation tests using only ephemeral publication fixtures."""

import asyncio
import hashlib
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from test_local_forecasts import PRODUCTS, bundle, publish_fixture, update_side, write  # noqa: F401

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


@pytest.fixture
def playback(client):
    first, second, gap, *_ = receive(client, "&start=51")

    def options(frame):
        meta = (frame["forecast"] or {}).get("meta", {})
        return dict(
            current_frame=frame["frame_time"],
            replay=dict(frame["selection"], sidecar_sha256=meta.get("sidecar_sha256")),
        )

    return options(first), options(second), options(gap)


def post_chat(client, message, view, context=None, **options):
    return client.post(
        "/api/chat", json=dict(message=message, context=context or {}, **view, **options)
    )


def republish_risk(root):
    """Replace both files with another internally consistent synthetic forecast."""
    path = root / "index.json"
    index = json.loads(path.read_bytes())
    entry = next(e for e in index["entries"] if e["stem"] == "1h_3h-0")
    frame_file = root / "1h_3h-0.frame.json"
    side_file = root / "1h_3h-0.sidecar.json"
    frame = json.loads(frame_file.read_bytes())
    side = json.loads(side_file.read_bytes())
    frame["probability_grid"][0][1] = 0.1
    row = next(r for r in side["risks"] if r["line_id"] == "FDR-92")
    row.update(exposed_towers=0, tower_prob_mean=0.1, risk_score=0.1, risk_level="蓝")
    entry["identity"]["frame_sha256"] = write(frame_file, frame)
    side["identity"] = entry["identity"]
    entry["sidecar_sha256"] = write(side_file, side)
    write(path, index)


@pytest.mark.parametrize(
    "question,follow,change",
    [
        ("当前帧线路风险", "FDR-92", "risk"),
        ("当前帧 FDR-91 风险", "那 FDR-92 呢？", "risk"),
        ("当前帧 FDR-91 风险", "那 FDR-92 呢？", "threshold"),
        ("当前帧 FDR-91 联合研判 起报前一小时", "那 FDR-92 呢？", "withdraw"),
        ("当前帧全域格点概率", "哪些线路需要重点值守？", "threshold"),
    ],
)
def test_followup_rejects_changed_publication(client, history, playback, question, follow, change):
    first, second, _ = playback
    initial = post_chat(client, question, first).json()
    pending = follow == "FDR-92"
    assert initial["outcome"] == ("clarify" if pending else "answered")
    context = initial["context"]
    assert context["replay_binding"] == dict(
        frame_time=parse_time(first["current_frame"]).isoformat(), **first["replay"]
    )
    if change == "withdraw":
        (history / "1h_3h-0.sidecar.json").unlink()
    elif change == "threshold":
        update_side(history, lambda identity: identity.update(threshold=0.82))
    else:
        republish_risk(history)
        fresh = client.get("/api/forecast", params=dict(time=first["current_frame"], **VIEW)).json()
        row = next(r for r in fresh["rank"] if r["line_id"] == "FDR-92")
        assert (row["risk_score"], row["risk_level"]) == (0.1, "蓝")
    response = post_chat(client, follow, first if pending else second, context)
    assert response.status_code == 503
    body = response.json()
    assert set(body) == {"ok", "error"} and not body["ok"]
    assert "版本" in body["error"] and "刷新" in body["error"]


def test_binding_survives_multiple_turns_and_explicit_changes(client, history, playback):
    first, second, gap = playback
    initial = post_chat(client, "当前帧线路风险", first).json()
    answered = post_chat(client, "FDR-91", second, initial["context"]).json()
    context = answered["context"]
    assert context["replay_binding"] == initial["context"]["replay_binding"]
    assert context["replay_binding"]["frame_time"] == "2026-06-15T12:45:00+08:00"
    update_side(history, lambda identity: identity.update(threshold=0.82))
    assert post_chat(client, "那 FDR-92 呢？", {}, context).status_code == 503
    # A different spelling of the same issue cannot drop the digest, even on budget exhaustion.
    limited = post_chat(client, "2026-06-15 12:45 FDR-92 风险", second, context, max_iterations=1)
    assert limited.status_code == 503
    observed = post_chat(client, "单独查该线路前一小时实况落雷", second, context).json()
    assert [row["tool"] for row in observed["trace"]] == ["query_lightning"]
    for q in ("那当前帧呢？", "2026-06-15 13:00 FDR-92 风险"):
        next_turn = post_chat(client, q, second, context).json()
        assert next_turn["outcome"] == "answered"
        assert next_turn["context"]["replay_binding"] == dict(
            frame_time=parse_time(second["current_frame"]).isoformat(), **second["replay"]
        )
    changed = post_chat(client, "3h_8 第2头", second, context).json()
    assert changed["context"]["replay_binding"]["product"] == "3h_8"
    missing = post_chat(client, "当前帧联合研判 起报前一小时", gap, context).json()
    assert missing["outcome"] == "partial"
    assert missing["context"]["replay_binding"]["sidecar_sha256"] is None


def test_missing_forecast_cannot_silently_appear_on_followup(client, playback):
    first, second, _ = playback
    # The browser saw no prediction. A publication has arrived before the next request.
    blank = dict(first, replay=dict(VIEW, sidecar_sha256=None))
    pending = post_chat(client, "当前帧线路风险", blank).json()
    assert pending["outcome"] == "clarify"
    late = post_chat(client, "FDR-92", second, pending["context"])
    assert late.status_code == 503 and "刷新" in late.json()["error"]
    fresh = post_chat(client, "当前帧 FDR-92 风险", first, pending["context"]).json()
    assert fresh["outcome"] == "answered"
    assert fresh["context"]["replay_binding"]["sidecar_sha256"] == first["replay"]["sidecar_sha256"]


def test_explicit_timestamp_restating_current_frame_checks_displayed_digest(
    client, history, playback
):
    first, second, _ = playback
    previous = post_chat(client, "当前帧 FDR-91 风险", second).json()
    update_side(history, lambda identity: identity.update(threshold=0.82))
    stale = post_chat(client, "当前帧（2026-06-15 12:45）FDR-92 风险", first, previous["context"])
    assert stale.status_code == 503 and "版本" in stale.json()["error"]
    other = post_chat(
        client, "当前帧改查 2026-06-15 13:00 的风险", first, previous["context"]
    ).json()
    assert other["context"]["replay_binding"] == previous["context"]["replay_binding"]


def test_legacy_replay_and_inconsistent_context(client, history, playback):
    first, _, _ = playback
    legacy = dict(first, replay=VIEW)
    initial = post_chat(client, "当前帧 FDR-91 风险", legacy).json()
    context = initial["context"]
    assert context["replay_binding"]["sidecar_sha256"] == first["replay"]["sidecar_sha256"]
    bad = dict(context, head=1)
    assert post_chat(client, "那 FDR-92 呢？", {}, bad).status_code == 422
    unknown = post_chat(client, "那 FDR-99 呢？", {}, context).json()
    assert unknown["outcome"] == "error" and "线路" in unknown["answer"]
    invalid = post_chat(client, "当前帧线路风险", dict(first, current_frame="无效"), context).json()
    assert invalid["outcome"] == "clarify" and "replay_binding" not in invalid["context"]
    update_side(history, lambda identity: identity.update(threshold=0.82))
    assert post_chat(client, "那 FDR-92 呢？", legacy, context).status_code == 503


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
