"""Replay chat integration tests. Never send a query to a remote model."""

import pytest
from test_june_hindcasts import publication  # noqa: F401

from agent.data_provider import ToolInputError
from realtime.replay_gateway import Question, respond

T = "2026-06-15T12:45:00+08:00"
NEXT = "2026-06-15T13:00:00+08:00"


@pytest.fixture(autouse=True)
def replay(monkeypatch, publication):  # noqa: F811
    monkeypatch.setenv("LIGHTNING_AGENT_PLANNER", "rule")


def ask(q, previous=None, frame=T, screen="following"):
    return respond(
        Question(
            message=q,
            current_frame=frame,
            screen=screen,
            context=(previous or {}).get("context", {}),
        )
    )


def data(reply):
    assert reply["outcome"] == "answered", reply["answer"]
    assert reply["trace"][0]["tool"] == "query_lightning"
    return reply["trace"][0]["result"]["data"]


@pytest.mark.parametrize(
    "q,n",
    [
        ("当前帧落雷最多的5个格点是哪些？", 5),
        ("这帧落雷次数排名前三的格点", 3),
        ("此刻落雷最多的十个网格是哪些？", 10),
        ("现在落雷最多的格点是哪个？", 1),
    ],
)
def test_hotspots(q, n):
    r = ask(q)
    assert r["trace"][0]["child_agent"] == "实时回放"
    x = data(r)
    assert x["start_time"] == T and x["end_time"] == NEXT
    assert len(x["hotspots"]) == n and x["hotspots"][0] == dict(cell_id=2806, count=92)
    assert x["total_strokes"] == 2319 and "发送时快照" in r["answer"]


@pytest.mark.parametrize("sign,total", [("正闪", 1045), ("负闪", 1274)])
def test_rank_polarity(sign, total):
    x = data(ask(f"当前帧{sign}最多的3个格点是哪些"))
    assert x["only_sign"] == sign and x["total_strokes"] == total
    assert x["frames"][0]["count"] == total and len(x["hotspots"]) == 3


def test_paging_does_not_move_window():
    a = ask("当前帧最强的5次落雷")
    d = data(a)["detail"]
    assert d["total"] == 2319 and d["items"][0]["current_ka"] == 148.2
    b = ask("下一页", a, frame=NEXT)
    assert data(b)["start_time"] == T and data(b)["detail"]["page"] == 2
    assert data(ask("上一页", b, frame=NEXT))["detail"] == d
    assert data(ask("当前帧落雷次数", b, frame=NEXT))["start_time"] == NEXT
    assert data(ask("查看当前帧第3页落雷明细"))["detail"]["page"] == 3


def test_live_details_and_followup():
    first = ask("当前帧最新3条负闪落雷明细")
    assert data(first)["detail"]["total"] == 1274
    positive = ask("那正闪呢？", first, frame=NEXT)
    x = data(positive)
    assert x["detail"]["total"] == 1045 and x["start_time"] == T
    assert all(item["current_ka"] > 0 for item in x["detail"]["items"])
    assert len(x["detail"]["items"]) == 3
    assert x["total_strokes"] == 2319


def test_line_snapshot_and_scope_reset():
    a = ask("当前帧 FDR-05 走廊落雷明细", screen="snapshot")
    x = data(a)
    assert "已锁定" in a["answer"]
    assert x["detail"]["total"] == 2 and {i["cell_id"] for i in x["detail"]["items"]} == {
        1962,
        2032,
    }
    assert data(ask("现在实时落雷怎么样？", a))["total_strokes"] == 2319
    assert ask("下一页", a)["outcome"] == "error"


@pytest.mark.parametrize(
    "state,word",
    [("disconnected", "中断"), ("ended", "结束"), ("stopped", "停止"), ("connecting", "连接")],
)
def test_no_stale_values(state, word):
    original = ask("当前帧落雷明细")
    r = ask("当前帧落雷次数", original, frame=None, screen=state)
    assert "2319" not in r["answer"] and word in r["answer"]
    assert not any(t["tool"] == "query_lightning" for t in r["trace"])
    with pytest.raises(ToolInputError):
        ask("当前帧落雷次数", original, screen=state)


def test_boundaries():
    assert ask("当前帧落雷次数", frame=None, screen=None)["outcome"] == "clarify"
    assert ask("当前帧落雷明细前21条")["outcome"] == "clarify"
    assert ask("当前帧落雷次数", frame="2026-06-15 12:46")["outcome"] == "clarify"
    assert ask("当前帧落雷最多的21个格点是哪些？")["outcome"] == "clarify"
    assert ask("查询未来3小时实况落雷")["outcome"] == "refused"
    assert ask("当前帧双头第2头格点 0 落雷概率")["trace"][0]["tool"] == "query_grid_probability"


def test_final_review_matches_streamed_replay():
    import json

    from fastapi.testclient import TestClient

    from realtime.replay_gateway import app

    with TestClient(app) as client:
        response = client.post(
            "/api/chat",
            headers={"accept": "application/x-ndjson"},
            json={
                "message": "当前帧全域落雷明细，前5条",
                "screen": "following",
                "current_frame": T,
            },
        )
    events = [json.loads(s) for s in response.iter_lines()]
    reviews = [e["row"] for e in events if e["type"] == "review"]
    final = events[-1]["result"]
    assert reviews == final["trace"]
    assert reviews[-1]["final_answer"] == final["answer"]
    assert "发送时快照" in final["answer"]


FRAME_14 = "2026-06-23T19:30:00+08:00"


@pytest.mark.parametrize("count", ["前10条", "前十条", "前 10 名", "10条"])
def test_explicit_detail_limit(count):
    result = ask("当前帧全域落雷明细，按时间顺序列出" + count + "。", frame=FRAME_14)
    d = data(result)["detail"]
    assert d["limited"] and d["total"] == 14
    assert len(d["items"]) == 10 and d["items"][-1]["cell_id"] == 2930
    assert "前 10 条" in result["answer"]
    assert all(x not in result["answer"] for x in ("页", "全部逐点", "热点格点", "19:35:52"))


def test_explicit_all_reuses_window():
    top = ask("当前帧全域落雷明细，前3条", frame=FRAME_14)
    result = ask("查看全部明细", top, frame=NEXT)
    d = data(result)
    assert d["start_time"] == FRAME_14
    assert not d["detail"]["limited"] and d["detail"]["size"] == 10
    assert "共 14 条" in result["answer"] and "第 1/2 页" in result["answer"]
    assert "下一页" not in result["answer"]
    last = data(ask("下一页", result, frame=NEXT))["detail"]
    assert [x["cell_id"] for x in last["items"]] == [1107, 1964, 1038, 2442]


def test_all_and_small_details():
    d = data(ask("当前帧全域全部落雷明细，每页5条", frame=FRAME_14))["detail"]
    assert not d["limited"] and d["size"] == 5 and len(d["items"]) == 5
    neg = ask("当前帧负闪落雷明细，前10条", frame=FRAME_14)
    assert len(data(neg)["detail"]["items"]) == 4 and "仅有 4 条" in neg["answer"]
    empty = ask("当前帧 FDR-05 走廊落雷明细前10条", frame=FRAME_14)
    assert data(empty)["detail"]["items"] == [] and "没有符合条件" in empty["answer"]
