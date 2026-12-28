"""Issue #17: only synthetic CSVs and an isolated test manifest."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from jsonschema import validate

from agent import local_observations as local
from realtime.replay_gateway import app
from scripts.agent_tools import TOOL_SCHEMAS, execute_tool
from scripts.lightning_agent import run_agent

START = "2026-06-15 11:45"
END = "2026-06-15 12:45"
LINE = "FDR-91"
POINTS = """time,in_grid,row,col,cell_id,current_ka
2026-06-15 12:44:59.999,1,0,0,0,-4.5
2026-06-15 11:44:59.999,1,0,0,0,-99
2026-06-15 11:45:00.000,1,0,0,0,3
2026-06-15 11:45:00.000,1,0,0,0,3
2026-06-15 11:48:02.663,0,-1,-1,-1,100
2026-06-15 12:00:00.000,1,64,70,4614,-8.25
2026-06-15 12:15:00.000,1,1,0,71,9
2026-06-15 12:45:00.000,1,0,0,0,-98
"""
TOWERS = """tower_id,line_id,grid_row,grid_col,cell_id,in_grid
T1,FDR-91,0,0,0,1
T2,FDR-91,0,0,0,1
T3,FDR-91,64,70,4614,1
T4,FDR-92,1,0,71,1
"""


def refresh_manifest(root):
    hashes = {
        name: hashlib.sha256((root / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for name in local.FILES
    }
    local.MANIFEST.write_text(json.dumps(hashes), encoding="utf-8")


@pytest.fixture
def source(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "local")
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(local, "MANIFEST", tmp_path / "hashes.json")
    for name, content in [
        (local.POINTS, POINTS),
        (local.TOWERS, TOWERS),
        (local.LINES, "line_id,tower_count\nFDR-91,3\nFDR-92,1\n"),
    ]:
        (tmp_path / name).write_text(content, encoding="utf-8-sig", newline="\r\n")
    refresh_manifest(tmp_path)
    return tmp_path


def query(**kwargs):
    return execute_tool("query_lightning", {"start_time": START, "end_time": END, **kwargs})


def test_local_joint_degrades_and_requeries(source):
    with TestClient(app) as c:
        context = {}
        for q, line in [
            (LINE + " 风险怎么样", LINE),
            (END + "，双头产品未来 3 小时，结合前一小时实况。", LINE),
            ("那 FDR-92 呢？", "FDR-92"),
        ]:
            r = c.post("/api/chat", json=dict(message=q, context=context)).json()
            context = r["context"]
            if not r["trace"]:
                assert q.startswith(LINE) and r["outcome"] == "clarify"
                continue
            assert not r["ok"] and r["outcome"] == "partial"
            assert r["completed_steps"] == [1] and r["plan"][-1]["status"] == "skipped"
            assert context["line_id"] == line and context["head"] == 2
            assert context["valid_end"] == "2026-06-15T15:45:00+08:00"
            assert r["trace"][0]["result"] == query(
                start_time=context["start_time"], end_time=context["end_time"], line_id=line
            )
            assert r["trace"][0]["result"]["summary"] in r["answer"]
            assert "预测" in r["answer"] and "模拟走廊" not in r["answer"]
            for followup, scope in [
                ("单独查询该线路的实况落雷。", line),
                ("那前一小时全域落雷呢？", None),
            ]:
                actual = c.post("/api/chat", json=dict(message=followup, context=context)).json()
                assert actual["outcome"] == "answered"
                (step,) = actual["trace"]
                assert step["args"] == dict(r["trace"][0]["args"], line_id=scope)
                assert step["result"] == execute_tool("query_lightning", step["args"])
        report = c.post(
            "/api/chat", json=dict(message="生成同一时刻的预警报告。", context=context)
        ).json()
        assert report["outcome"] == "error" and "不可用" in report["answer"]
        assert [t["tool"] for t in report["trace"]] == ["get_data_capabilities"]


def test_area_and_corridor(source):
    area = query()
    validate(area["data"], TOOL_SCHEMAS["query_lightning"]["output"])
    assert area["sources"] == [local.POINTS]
    d = area["data"]
    assert (d["total_strokes"], d["active_cells"], d["positive"], d["negative"]) == (5, 3, 3, 2)
    assert d["max_current_ka"] == 9 and d["current_unit"] == "kA"
    assert d["hotspots"] == [
        {"cell_id": 0, "count": 3},
        {"cell_id": 71, "count": 1},
        {"cell_id": 4614, "count": 1},
    ]
    line = query(line_id=LINE, end_time=END, top_n=1)
    assert line["sources"] == list(local.FILES)
    assert line["caveats"] and "模拟" not in str(line)
    d = line["data"]
    assert d["total_strokes"] == 4 and d["active_cells"] == 2
    assert d["max_current_ka"] == 8.25 and d["positive"] == d["negative"] == 2
    assert d["hotspots"] == [{"cell_id": 0, "count": 3}]
    assert "前 1 个格点共 3 次（占 75.0%），其余 1 个格点共 1 次，合计 4 次" in line["summary"]
    assert "全部 3 个活跃格点" in area["summary"]
    assert [f["count"] for f in d["frames"]] == [2, 1, 0, 1]
    assert [f["max_abs_ka"] for f in d["frames"]] == [3, 8.25, None, 4.5]


def test_exact_window_and_timezone(source):
    utc = query(start_time="2026-06-15T03:45:00Z", end_time="2026-06-15T12:45:00+08:00")
    assert dict(utc["data"], requested_time=START) == query()["data"]
    sub = query(start_time=START + ":00.001", end_time="2026-06-15 12:44:59.999")["data"]
    assert sub["total_strokes"] == 2 and sub["frame_time"].endswith("11:45:00+08:00")
    empty = query(start_time="2026-06-30 00:00", end_time="2026-07-01 00:00")["data"]
    assert len(empty["frames"]) == 96 and not empty["hotspots"]
    assert empty["positive"] == empty["negative"] == empty["total_strokes"] == 0
    assert empty["max_current_ka"] is None


@pytest.mark.parametrize(
    "args",
    [
        {"start_time": "2026-05-31 23:59"},
        {"start_time": "2026-06-30 23:01"},
        {"end_time": START},
        {"end_time": "2026-07-01 00:00:00.001"},
        {"line_id": "FDR-99"},
        {"start_time": "2026-06-15 11:450"},
        {"top_n": 0},
    ],
)
def test_invalid_queries(source, args):
    reply = query(**args)
    assert not reply["ok"] and set(reply) == {"ok", "tool", "error"}


@pytest.mark.parametrize(
    "old,new",
    [
        ("current_ka", "wrong_column"),
        ("-4.5", "NaN"),
        ("64,70,4614", "64,70,4615"),
        ("12:15:00.000", "bad_time"),
        ("1,1,0,71", "2,1,0,71"),
    ],
)
def test_bad_columns_or_values(source, old, new):
    (source / local.POINTS).write_text(POINTS.replace(old, new), encoding="utf-8")
    refresh_manifest(source)
    reply = query()
    assert not reply["ok"]
    assert any(word in reply["error"] for word in ("数据", "落雷", "格点"))
    assert "Traceback" not in str(reply) and str(source) not in str(reply)


@pytest.mark.parametrize("name", local.FILES)
def test_missing_or_changed_files_after_warmup(source, name):
    assert query()["ok"]
    file = source / name
    file.write_bytes(file.read_bytes() + b"\n")
    assert "校验失败" in query()["error"]
    file.unlink()
    for result in [execute_tool("get_data_capabilities", {}), query()]:
        assert not result["ok"] and "不可用" in result["error"]
        assert "data" not in result and "模拟" not in str(result)


def test_wrong_tower_mapping(source):
    (source / local.TOWERS).write_text(TOWERS.replace("T2,FDR-91", "T2,FDR-92"), encoding="utf-8")
    refresh_manifest(source)
    assert "台账" in query()["error"]


def test_no_mock_fallback(source, monkeypatch):
    with TestClient(app) as client:
        result = client.get("/api/capabilities").json()
        d = result["data"]
        assert not d["is_mock"] and d["line_ids"] == [LINE, "FDR-92"]
        assert (
            d["registered_products"] == [] and d["data_version"] == query()["data"]["data_version"]
        )
        assert set(d["available_tools"]) == {"query_lightning", "get_data_capabilities"}
        assert d["time"]["end_exclusive"] == "2026-07-01T00:00:00+08:00"
        assert client.get("/api/replay").status_code == 503
        assert client.get("/api/tools").json()["data_source"] == "local"
        for q in ["格点概率", "生成报告 起报前一小时", LINE + " 风险", "线路排行"]:
            reply = run_agent("2026-06-01 08:00 " + q)
            assert not reply["is_mock"] and reply["outcome"] == "error"
            assert "不可用" in reply["answer"]
        monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "invalid")
        assert not query()["ok"]
        monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "mock")
        assert client.get("/api/capabilities").json()["data"]["is_mock"]


def test_aq3_chat_and_followup(source):
    with TestClient(app) as client:

        def ask(q, **kwargs):
            resp = client.post("/api/chat", json={"message": q, **kwargs})
            assert resp.status_code == 200
            reply = resp.json()
            assert reply["ok"] and reply["outcome"] == "answered" and not reply["is_mock"]
            assert "模拟" not in reply["answer"]
            return reply

        first = ask(f"查询 {START} 至 12:45 全域实况落雷，并统计 {LINE} 走廊落雷")
        assert [s["tool"] for s in first["trace"]] == ["query_lightning"] * 2
        assert first["trace"][0]["result"] == query(end_time=END)
        assert first["trace"][1]["result"] == query(end_time=END, line_id=LINE)
        assert all(s["result"]["summary"] in first["answer"] for s in first["trace"])
        assert set(first["sources"]) == set(local.FILES)
        second = ask("那 FDR-92 呢？", context=first["context"])
        assert second["context"]["end_time"] == first["context"]["end_time"]
        assert second["trace"][0]["args"]["start_time"] == START
        assert second["trace"][0]["result"]["data"] == query(end_time=END, line_id="FDR-92")["data"]
        assert second["trace"][0]["result"]["data"]["total_strokes"] == 1
        live = ask("当前落雷情况", current_frame="2026-06-15T04:00:00Z")
        assert live["trace"][0]["result"]["data"]["total_strokes"] == 1


def test_missing_corridor_prompts_and_retains_window(source):
    first = run_agent(f"{START} 至 12:15 走廊落雷")
    assert not first["trace"] and first["outcome"] == "clarify"
    reply = run_agent(LINE, context=first["context"])
    assert reply["outcome"] == "answered"
    assert reply["trace"][0]["result"]["data"]["total_strokes"] == 3
    assert reply["context"]["end_time"] == "2026-06-15T12:15:00+08:00"


@pytest.fixture
def ask_local(source):
    with TestClient(app) as client:

        def ask(message, previous=None):
            context = previous["context"] if previous else {}
            response = client.post("/api/chat", json={"message": message, "context": context})
            assert response.status_code == 200
            reply = response.json()
            assert not reply["is_mock"]
            return reply

        yield ask


def assert_window(reply, scopes):
    assert reply["outcome"] == "answered" and reply["ok"]
    assert "pending_scope" not in reply["context"]
    assert [step["args"]["line_id"] for step in reply["trace"]] == scopes
    for step in reply["trace"]:
        assert step["tool"] == "query_lightning"
        data = step["result"]["data"]
        assert data["start_time"] == "2026-06-15T11:45:00+08:00"
        assert data["end_time"] == "2026-06-15T12:15:00+08:00"
        assert len(data["frames"]) == 2
        assert step["result"]["summary"] in reply["answer"]


@pytest.mark.parametrize(
    "window",
    [
        "2026-06-15 11:45-12:15",
        "2026-06-15 11:45- 12:15",
        "2026-06-15 11:45 - 12:15",
        "2026-06-15T03:45:00Z 至 2026-06-15T04:15:00Z",
        "2026-06-14T22:45-05:00 至 2026-06-14T23:15-05:00",
        "2026-06-14 22:45-05:00 至 2026-06-14 23:15-05:00",
    ],
)
def test_local_range_and_offset_pairs(ask_local, window):
    reply = ask_local(f"查询 {window} 全域实况落雷，并统计 {LINE} 走廊落雷")
    assert_window(reply, [None, LINE])


def test_single_iso_offset_remains_an_instant(source):
    stamp = "2026-06-14T22:45:00-05:00"
    direct = query(start_time=stamp)
    assert direct["data"]["start_time"] == "2026-06-15T11:45:00+08:00"
    reply = run_agent(f"{stamp} 起一小时全域落雷")
    assert reply["trace"][0]["result"]["data"] == direct["data"]


@pytest.mark.parametrize(
    "label", ["线路", "走廊", "馈线", "FDR92 线路", "fdr_92", "FDR 92", "FDR-92.5"]
)
@pytest.mark.parametrize("in_context", [True, False])
def test_line_must_be_confirmed_before_query(ask_local, label, in_context):
    window = f"{START} 至 12:15"
    old = ask_local(f"{window} {LINE} 走廊落雷") if in_context else None
    reply = ask_local(f"{'那' if old else window} {label}落雷次数", old)
    assert reply["outcome"] == "clarify" and reply["trace"] == []
    assert "线路编号" in reply["answer"] and reply["context"]["line_id"] is None
    assert_window(ask_local("FDR-92", reply), ["FDR-92"])


@pytest.mark.parametrize(
    "turns",
    [
        [f"全域落雷和 {LINE} 走廊落雷", f"{START} 至 12:15"],
        [f"{START}-12:15 全域落雷和走廊落雷", LINE],
        ["全域和线路落雷", LINE, f"{START}-12:15"],
        ["全域和走廊落雷", f"{START} 至 12:15", "FDR91", LINE],
    ],
)
def test_pending_aq3_survives_partial_answers_once(ask_local, turns):
    reply = None
    for message in turns[:-1]:
        reply = ask_local(message, reply)
        assert reply["outcome"] == "clarify" and not reply["trace"]
        assert reply["context"]["pending_scope"] == "both"
    complete = ask_local(turns[-1], reply)
    assert_window(complete, [None, LINE])
    assert_window(ask_local("那 FDR-92 呢？", complete), ["FDR-92"])


def test_pending_scopes_can_be_overridden(ask_local):
    pending = ask_local(f"{START}-12:15 全域落雷和线路落雷")
    assert_window(ask_local("只查全域", pending), [None])
    assert_window(ask_local(f"改查 {LINE} 走廊", pending), [LINE])
    assert_window(ask_local(f"{START}-12:15 全域落雷"), [None])
