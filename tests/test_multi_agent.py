"""Black-box conversations plus fault injection at specialist boundaries."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from agent.data_provider import DataError
from realtime.replay_gateway import app
from scripts.agent_tools import CORE_TOOLS, execute_tool
from scripts.lightning_agent import build_worker

T = "2026-06-01 08:00"
A = "MOCK-LINE-001"
B = "MOCK-LINE-002"
JOINT = f"{T} 联合研判 {A} 风险，双头产品未来 3 小时"
TOOLS = ["query_lightning", "assess_line_risk", "query_grid_probability"]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "mock")
    with TestClient(app) as c:
        yield c


def ask(client, message, context=None, **kwargs):
    response = client.post("/api/chat", json=dict(message=message, context=context or {}, **kwargs))
    assert response.status_code == 200
    return response.json()


def names(r):
    return [x["tool"] for x in r["trace"]]


def test_full_conversation(client):
    for line in ("FDR-05", A):
        first = ask(client, line + " 风险怎么样？")
        assert "起报时刻" in first["answer"] and first["outcome"] == "clarify"
        assert first["plan"] == first["trace"] == first["evidence"] == []
    r = ask(client, T + "，双头产品未来 3 小时，结合前一小时实况。", first["context"])
    assert names(r) == TOOLS and r["outcome"] == "answered"
    assert r["max_iterations"] == 6 and r["iterations"] == 4
    assert [t["subgraph"] for t in r["plan"]] == ["实况与历史", "线路研判", "格点预测"]
    assert [t["decision"] for t in r["trace"]] == ["continue", "continue", "finish"]
    assert r["completed_steps"] == [1, 2, 3]
    ctx = r["context"]
    assert (ctx["product"], ctx["head"]) == ("1h_3h", 2)
    assert ctx["start_time"] == "2026-06-01T07:00:00+08:00"
    assert ctx["end_time"] == ctx["valid_start"] == "2026-06-01T08:00:00+08:00"
    assert ctx["valid_end"] == "2026-06-01T11:00:00+08:00"
    for plan, trace, ev in zip(r["plan"], r["trace"], r["evidence"], strict=True):
        assert plan["status"] == "completed" and trace["elapsed_ms"] >= 0
        assert plan["args"] == trace["args"] and plan["subgraph"] == trace["agent"]
        assert ev["tool_call_id"] == trace["tool_call_id"]
        assert ev["sources"] == trace["result"]["sources"]
        assert trace["result"]["summary"] in r["answer"]
    switched = ask(client, "那 " + B + " 呢？", ctx)
    assert switched["context"] == dict(ctx, line_id=B)
    assert names(switched) == TOOLS
    assert all(t["args"]["line_id"] == B for t in switched["trace"])
    assert not {x["tool_call_id"] for x in switched["trace"]}.intersection(
        x["tool_call_id"] for x in r["trace"]
    )
    report = ask(client, "生成同一时刻的预警报告。", switched["context"])
    assert names(report) == ["get_data_capabilities", "build_report"]
    assert report["ok"] and report["iterations"] == 3
    data = report["trace"][-1]["result"]["data"]
    assert data["markdown"] in report["answer"] and "关注线路 " + B in report["answer"]
    for record in [data] + [
        e["data"]
        for e in data["evidence"]
        if e["tool"] in {"assess_line_risk", "query_grid_probability", "rank_risk_lines"}
    ]:
        assert all(record[k] == ctx[k] for k in ("product", "head", "valid_start", "valid_end"))
        assert record["is_mock"] and record["model_version"].startswith("synthetic:")
    assert not ask(client, "生成同一时刻的预警报告。")["trace"]


def test_shared_budget(client):
    for n in (1, 2, 3):
        r = ask(client, JOINT, max_iterations=n)
        assert not r["ok"] and r["outcome"] == "limit" and r["decision"] == "limit"
        assert names(r) == TOOLS[:n] and r["iterations"] == n
        assert "风险分" not in r["answer"] and "最大工具调用轮次" in r["answer"]


def test_concurrent_windows(client):
    barrier = Barrier(2)

    def conversation(line, hour, head):
        with TestClient(app) as c:
            ctx = ask(c, line + " 风险")["context"]
            barrier.wait(timeout=10)
            r = ask(c, f"2026-06-01 {hour}:00 3h_8 第{head}头 联合研判", ctx)
            assert names(r) == TOOLS
            assert all(t["args"]["line_id"] == line for t in r["trace"])
            assert r["context"]["time"].endswith(hour + ":00")
            assert r["context"]["head"] == head
            assert not ask(c, "刚才那条线呢")["trace"]
            return {t["tool_call_id"] for t in r["trace"]}

    with ThreadPoolExecutor(2) as pool:
        one = pool.submit(conversation, A, "08", 1)
        two = pool.submit(conversation, B, "18", 3)
        assert one.result().isdisjoint(two.result())


def test_switch_cell_head_frame_and_product(client):
    first = ask(client, T + " 格点 2307 概率 1h_24 第2头")
    ctx = first["context"]
    assert ctx["valid_start"] == "2026-06-01T09:00:00+08:00"
    ctx["valid_start"] = "不可信时间"
    moved = ask(client, "2026-06-01 23:59 格点 0", ctx)
    assert moved["context"]["valid_start"] == "2026-06-02T00:45:00+08:00"
    assert moved["trace"][0]["args"]["cell_id"] == 0
    prompt = ask(client, "改成 3h×8", moved["context"])
    assert prompt["outcome"] == "clarify" and not prompt["trace"]
    assert not prompt["context"].get("head") and "valid_start" not in prompt["context"]
    changed = ask(client, "第 3 个预测头", prompt["context"])
    assert changed["context"]["valid_start"] == "2026-06-02T05:45:00+08:00"
    assert changed["context"]["valid_end"] == "2026-06-02T08:45:00+08:00"
    line = ask(client, "那 " + B + " 呢", changed["context"])
    assert line["trace"][0]["args"] == dict(
        time="2026-06-01 23:59", line_id=B, cell_id=None, forecast=dict(product="3h_8", head=3)
    )
    area = ask(client, "全域呢", line["context"])
    assert area["trace"][0]["args"]["line_id"] is None


@pytest.mark.parametrize(
    "question",
    [
        "第0头",
        "第3头",
        "第1.5头",
        "head=abc",
        "第1头和第2头",
        "产品 4h_8",
        "双头 第1头 未来3小时",
        "预测头 -1",
        "1h_24 和 3h_8",
        "第2x头",
    ],
)
def test_bad_forecast_never_inherits_old_head(client, question):
    r = ask(client, question, dict(intent="line", time=T, line_id=A, product="1h_3h", head=2))
    assert r["outcome"] == "clarify" and not r["trace"]


@pytest.mark.parametrize("frame", [None, "bad", "2026-06-01 10:01", "2026-06-02 00:00"])
def test_no_stale_live_frame(client, frame):
    r = ask(client, "当前落雷", dict(time=T, line_id=A), current_frame=frame)
    assert r["outcome"] == "clarify" and not r["trace"] and "回放帧" in r["answer"]


@pytest.mark.parametrize(
    "context", [{"evidence": []}, {"head": True}, {"product": "fake"}, {"cell_id": -1}]
)
def test_invalid_context(client, context):
    assert (
        client.post("/api/chat", json={"message": "格点概率", "context": context}).status_code
        == 422
    )


def test_missing_file_retains_only_observed_evidence(client, monkeypatch):
    def unavailable():
        raise DataError("预测文件缺失。")

    monkeypatch.setattr("scripts.agent_tools.provider", unavailable)
    r = ask(client, JOINT)
    assert not r["ok"] and r["outcome"] == "partial" and names(r) == TOOLS[:2]
    assert r["trace"][0]["result"]["summary"] in r["answer"]
    assert "预测文件缺失" in r["answer"] and "风险分" not in r["answer"]
    assert r["completed_steps"] == [1] and len(r["evidence"]) == 1
    assert [s["status"] for s in r["plan"]] == ["completed", "failed", "skipped"]
    assert r["trace"][-1]["decision"] == "partial"
    assert ask(client, "那 " + B + " 呢", r["context"])["trace"][0]["args"]["line_id"] == B


def test_corrupt_evidence(client, monkeypatch):
    original = CORE_TOOLS["query_grid_probability"]

    def mismatch(**args):
        r = original(**args)
        r["data"]["head"] = 1
        r["summary"] = "错误的预测头"
        return r

    monkeypatch.setitem(CORE_TOOLS, "query_grid_probability", mismatch)
    r = ask(client, JOINT)
    assert r["outcome"] == "partial" and "错误的预测头" not in str(r)
    assert r["completed_steps"] == [1, 2]


def test_restricted_worker():
    r = build_worker("格点预测").invoke(dict(name="assess_line_risk", args=dict(time=T, line_id=A)))
    assert not r["result"]["ok"] and "权限" in r["result"]["error"]


def test_invalid_tool_selection():
    r = execute_tool(
        "query_grid_probability", dict(time=T, forecast={"product": "3h_8", "head": 9})
    )
    assert not r["ok"] and "预测头" in r["error"]


def test_capability_stops_report(client, monkeypatch):
    original = CORE_TOOLS["get_data_capabilities"]

    def disabled():
        r = original()
        r["data"]["available_tools"].remove("build_report")
        return r

    monkeypatch.setitem(CORE_TOOLS, "get_data_capabilities", disabled)
    r = ask(client, T + " 生成报告")
    assert not r["ok"] and r["decision"] == "stop" and "不可用" in r["answer"]
    assert names(r) == ["get_data_capabilities"] and r["plan"][-1]["status"] == "skipped"


def test_replan_after_capability_observation(client, monkeypatch):
    original = CORE_TOOLS["get_data_capabilities"]

    def restricted():
        r = original()
        r["data"]["synthetic_heads"]["1h_3h"] = 1
        return r

    monkeypatch.setitem(CORE_TOOLS, "get_data_capabilities", restricted)
    r = ask(client, T + " 双头 未来3小时 生成报告")
    assert r["outcome"] == "clarify" and names(r) == ["get_data_capabilities"]
    assert r["plan"][-1]["status"] == "skipped" and not r["context"].get("head")
    assert not ask(client, "再生成报告", r["context"])["trace"]
    changed = ask(client, "第1头", r["context"])
    assert changed["outcome"] == "answered" and changed["context"]["head"] == 1


def test_live_update_replaces_issue_time_and_keeps_line(client):
    ctx = ask(client, JOINT)["context"]
    moved = ask(client, "那当前帧呢？", ctx, current_frame="2026-06-01T03:00:00Z")
    assert names(moved) == TOOLS
    assert moved["context"]["valid_end"] == "2026-06-01T14:00:00+08:00"
    assert moved["context"]["line_id"] == A
    pending = ask(client, "当前走廊概率", current_frame="bad")
    assert not pending["trace"] and not pending["context"].get("time")


@pytest.mark.parametrize(
    "product,head,expected",
    [
        ("1h_24", 24, "2026-06-02T08:00:00+08:00"),
        ("3h_8", 8, "2026-06-02T08:00:00+08:00"),
        ("1h_3h", 1, "2026-06-01T09:00:00+08:00"),
    ],
)
def test_product_consistency(client, product, head, expected):
    r = ask(client, f"{T} 联合研判 {A} {product} head={head}")
    assert r["outcome"] == "answered"
    risk, grid = [x["result"]["data"] for x in r["trace"][1:]]
    assert risk["valid_end"] == grid["valid_end"] == expected
    cells = {c["cell_id"]: c["probability"] for c in grid["top_cells"]}
    assert risk["tower_prob_mean"] == pytest.approx((2 * cells[2307] + cells[2308]) / 3)


def test_grid_missing_line_followup(client):
    r = ask(client, "走廊格点概率，双头未来1小时")
    assert not r["trace"] and "线路编号" in r["answer"]
    timed = ask(client, T, r["context"])
    assert not timed["trace"] and "线路编号" in timed["answer"]
    ready = ask(client, B, timed["context"])
    assert names(ready) == ["query_grid_probability"]
    assert ready["trace"][0]["args"]["line_id"] == B
    assert ready["context"]["head"] == 1
