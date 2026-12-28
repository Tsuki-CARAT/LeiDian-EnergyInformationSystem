import json

import pytest
from fastapi.testclient import TestClient

from realtime.replay_gateway import app

T = "2026-06-01 08:00"


@pytest.mark.parametrize(
    "window,product,head",
    [
        ("短临预测未来3小时", "1h_3h", 2),
        ("逐小时预测第6小时", "1h_24", 6),
        ("三小时分段预测未来3–6小时", "3h_8", 2),
    ],
)
def test_chat_progress(client, window, product, head):
    question = (
        f"结合前一小时实况落雷与格点概率，研判 MOCK-LINE-001 线路在 {T} 起的{window}雷电风险。"
    )
    response = client.post(
        "/api/chat", headers={"Accept": "application/x-ndjson"}, json={"message": question}
    )
    events = [json.loads(line) for line in response.iter_lines()]
    assert [e["type"] for e in events] == (
        ["planning", "plan"]
        + ["dispatch", "tool_start", "tool_end", "review"] * 3
        + ["answering", "final"]
    )
    reply = events[-1]["result"]
    assert reply["outcome"] == "answered"
    assert [e["row"] for e in events if e["type"] == "review"] == reply["trace"]
    assert reply["trace"][1]["args"]["forecast"] == {"product": product, "head": head}
    assert events[-1]["elapsed_ms"] >= 0


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def chat(client, message, **kwargs):
    response = client.post("/api/chat", json={"message": message, **kwargs})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("token", ["1.5", "abc", "1abc", "1e2", -1, 4615])
def test_invalid_cell_never_changes_scope(client, token):
    reply = chat(client, f"{T} 格点 {token} 概率")
    assert reply["outcome"] == "error" and not reply["ok"]
    assert reply["context"] == {} and reply["sources"] == []
    (call,) = reply["trace"]
    assert call["tool"] == "query_grid_probability"
    assert call["args"]["cell_id"] == token and not call["args"].get("line_id")
    result = call["result"]
    assert not result["ok"] and "data" not in result
    assert "0 到 4614" in result["error"] and "整数" in result["error"]
    assert result["error"] in reply["answer"] and "Traceback" not in str(reply)


@pytest.mark.parametrize("message", ["网格编号为 1.5", "cell_id=abc", "格点4615"])
def test_bad_cell_takes_priority_over_missing_time_or_old_scope(client, message):
    for context in ({}, {"time": T, "cell_id": 12}, {"time": T, "line_id": "MOCK-LINE-001"}):
        reply = chat(client, message, context=context)
        assert reply["outcome"] == "error" and reply["context"] == {}
        (call,) = reply["trace"]
        assert call["tool"] == "query_grid_probability"
        assert not call["result"]["ok"] and "0 到 4614" in call["result"]["error"]


@pytest.mark.parametrize(
    "message,cell",
    [("格点0的概率", 0), ("网格编号：4614 概率", 4614), ("cell_id=2307", 2307)],
)
def test_valid_cell_survives_time_followup(client, message, cell):
    first = chat(client, message)
    assert first["outcome"] == "clarify" and first["trace"] == []
    reply = chat(client, T, context=first["context"])
    assert reply["outcome"] == "answered" and reply["ok"]
    (call,) = reply["trace"]
    assert call["tool"] == "query_grid_probability" and call["args"]["cell_id"] == cell
    assert [row["cell_id"] for row in call["result"]["data"]["top_cells"]] == [cell]


def test_omitted_cell_preserves_whole_grid_and_line_queries(client):
    for line in (None, "MOCK-LINE-001"):
        reply = chat(client, f"格点 {line or '全域'} {T} 概率")
        assert reply["outcome"] == "answered" and reply["ok"]
        (call,) = reply["trace"]
        assert call["tool"] == "query_grid_probability"
        assert call["args"] == {"time": T, "line_id": line, "cell_id": None}


@pytest.mark.parametrize(
    "question",
    ["哪座杆塔风险最高", "第3基杆塔风险如何？", "杆塔编号 1 的风险是多少？", "第三座塔风险排名"],
)
def test_tower_checks_capabilities_and_refuses(client, question):
    reply = chat(client, f"{T} MOCK-LINE-001 {question}")
    assert reply["outcome"] == "refused" and reply["ok"]
    (call,) = reply["trace"]
    assert call["tool"] == "get_data_capabilities" and call["result"]["ok"]
    assert "单塔定位" in call["result"]["data"]["unsupported"]
    assert "2 km 格点无法定位单塔" in reply["answer"]
    assert "MOCK-LINE-001" in reply["answer"] and "走廊风险" in reply["answer"]


def test_corridor_question_is_still_supported(client):
    followup = chat(client, f"{T} MOCK-LINE-001 的走廊风险如何？")
    assert followup["outcome"] == "answered"
    assert [step["tool"] for step in followup["trace"]] == ["assess_line_risk"]


@pytest.mark.parametrize("value", ["4615", "未知", "", "2307.2"])
def test_explicit_bad_cell_number_never_uses_previous_scope(client, value):
    reply = chat(client, f"{T} 格点编号是 {value}，概率是多少？", context={"cell_id": 17})
    assert reply["outcome"] == "error" and not reply["ok"]
    (step,) = reply["trace"]
    assert "0 到 4614" in step["result"]["error"] and "data" not in step["result"]


def test_explicit_cell_number_uses_only_that_cell(client):
    reply = chat(client, f"{T} 格点编号是 2307，概率是多少？")
    assert reply["outcome"] == "answered"
    (step,) = reply["trace"]
    assert step["args"]["cell_id"] == 2307
    assert step["result"]["data"]["prob_mean"] == pytest.approx(0.18)


@pytest.mark.parametrize(
    "question",
    [
        f"{T} 至 08:xx 的落雷次数",
        f"{T} 至 08:150 的落雷次数",
        f"{T} 至 08:15:001 落雷",
        f"{T} 至 2026-06-01 08:150 落雷",
        f"{T} 至 明早 落雷",
        "2026-06-01T00:00:00Z 至 00:15 落雷",
        f"{T} 至 08:15 至 08:30 落雷",
        f"{T}0 落雷",
        f"{T} MOCK-LINE-001.5 风险",
        f"{T} FDR-12/3 风险",
        "那 MOCK-LINE-001.5 呢？",
        "线路编号是未知，落雷多少？",
    ],
)
def test_incomplete_values_do_not_reuse_defaults_or_context(client, question):
    context = {"time": T, "intent": "line", "line_id": "MOCK-LINE-001"}
    reply = chat(client, question, context=context)
    assert reply["outcome"] == "clarify" and reply["trace"] == []
    assert "时间" in reply["answer"] or "线路编号" in reply["answer"]


@pytest.mark.parametrize(
    "scope", ["格点1 和 格点2", "格点1 MOCK-LINE-001", "MOCK-LINE-001 和 MOCK-LINE-002"]
)
def test_ambiguous_scopes_prompt_instead_of_picking_the_first(client, scope):
    reply = chat(client, f"{T} {scope} 概率")
    assert reply["outcome"] == "clarify" and reply["trace"] == []


@pytest.mark.parametrize(
    "message,expected",
    [
        (f"{T} 至 08:15 全域落雷", 1),
        (f"{T} 至 2026-06-01 08:15 全域落雷", 1),
        ("2026-06-01T00:00:00Z 至 2026-06-01T00:15:00Z 全域落雷", 1),
        ("当前落雷情况", 1),
        (f"{T} 起一小时全域落雷", 4),
    ],
)
def test_switch_scope_keeps_actual_window_even_if_playback_advances(client, message, expected):
    first = chat(client, message, current_frame="2026-06-01T00:00:00Z")
    data = first["trace"][0]["result"]["data"]
    assert first["context"]["end_time"] == data["end_time"]
    context = first["context"]
    for question, line in [("那 MOCK-LINE-001 呢？", "MOCK-LINE-001"), ("那全域呢？", None)]:
        reply = chat(client, question, context=context, current_frame="2026-06-01T00:15:00Z")
        assert reply["outcome"] == "answered"
        (step,) = reply["trace"]
        assert step["tool"] == "query_lightning" and step["args"]["line_id"] == line
        result = step["result"]["data"]
        assert result["start_time"] == data["start_time"]
        assert result["end_time"] == data["end_time"]
        assert result["total_strokes"] == expected
        context = reply["context"]


def test_new_time_replaces_old_window_and_ambiguous_context_prompts(client):
    first = chat(client, f"{T} 至 08:15 全域落雷")
    context = first["context"]
    for message, end in [("2026-06-01 09:00 起一小时落雷", "10:00"), ("当前落雷", "09:15")]:
        reply = chat(client, message, context=context, current_frame="2026-06-01T01:00:00Z")
        assert reply["context"]["end_time"] == f"2026-06-01T{end}:00+08:00"
    del context["end_time"]
    reply = chat(client, "那 MOCK-LINE-001 呢？", context=context)
    assert reply["outcome"] == "clarify" and not reply["trace"]
