import pytest
from fastapi.testclient import TestClient

from realtime.replay_gateway import app

T = "2026-06-01 08:00"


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


def test_tower_ranking_checks_capabilities_and_refuses(client):
    reply = chat(client, f"{T} MOCK-LINE-001 哪座杆塔风险最高")
    assert reply["outcome"] == "refused" and reply["ok"]
    (call,) = reply["trace"]
    assert call["tool"] == "get_data_capabilities" and call["result"]["ok"]
    assert "单塔定位" in call["result"]["data"]["unsupported"]
    assert "2 km 格点无法定位单塔" in reply["answer"]
    assert "MOCK-LINE-001" in reply["answer"] and "走廊风险" in reply["answer"]

    followup = chat(client, f"{T} MOCK-LINE-001 的走廊风险如何？")
    assert followup["outcome"] == "answered"
    assert [step["tool"] for step in followup["trace"]] == ["assess_line_risk"]
