"""Regression coverage for the desk's MT01/02/05/06/10 follow-ups, entirely offline."""

import json

import pytest
from fastapi.testclient import TestClient
from test_local_forecasts import update_side

from agent.conversation import Memory, plan_turn
from agent.deepseek_planner import DeepSeekPlanner
from realtime.replay_gateway import app

pytest_plugins = ["test_deepseek_desk"]

WHEN = "2026-06-15 12:45"
RANK = f"{WHEN} 双头第2头 重点值守排行"
LINE = f"{WHEN} 双头第2头 FDR-91 风险"
JOINT = f"{WHEN} 双头第2头 FDR-91 联合研判 起报前一小时"
REF = "刚才风险最高的那条线路呢？"


@pytest.fixture
def desk(wire):
    with TestClient(app) as client:
        yield client


def ask(desk, message, prev=None, **kwargs):
    body = dict(message=message, context=prev["context"] if prev else {}, **kwargs)
    r = desk.post("/api/chat", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_ranking_and_why(desk, wire):
    rank = ask(desk, RANK)
    line = ask(desk, REF, rank, replay={"product": "1h_3h", "head": 2, "line_id": "FDR-92"})
    assert line["effective_scope"]["line_id"] == "FDR-91" and "0.6000" in line["answer"]
    why = ask(desk, "它为什么风险最高？", line)
    rows = why["analysis"]["rows"]
    assert [x["line_id"] for x in rows] == ["FDR-91", "FDR-92"]
    assert rows[0]["factors"]["history_factor"] == 1.2 and "历史故障系数更高" in why["answer"]
    assert "FDR-" not in str(wire) and "2026-" not in str(wire)
    for context in ({}, dict(rank["context"], memory_id="0" * 32)):
        empty = ask(desk, REF, {"context": context})
        assert (
            empty["outcome"] == "clarify" and not empty["trace"] and "FDR-05" not in empty["answer"]
        )
    for q in ("哪座杆塔风险最高？", "比较跳闸概率", "带电检修风险最高吗"):
        assert ask(desk, q, rank)["outcome"] == "refused"
    assert ask(desk, "比较未来3.5小时风险", rank)["outcome"] == "clarify"
    assert (
        desk.post(
            "/api/chat", json=dict(message=REF, context=dict(rank["context"], ranking=[]))
        ).status_code
        == 422
    )


def test_tie_requires_choice(desk):
    from agent.conversation import recall

    context = ask(desk, RANK)["context"]
    m = Memory(key=recall(context).key, ranking=(("FDR-91", 0.5), ("FDR-92", 0.5)))
    plan = plan_turn(REF, context, None, m)
    assert plan.missing == ("line_id",) and plan.targets == ("FDR-91", "FDR-92") and not plan.steps


def test_collect_and_confirm_once(desk, wire):
    r = ask(desk, "FDR-91 风险怎么样？")
    form = r["clarification"]
    assert form["missing"] == ["time", "forecast"] and form["known"]["line_id"] == "FDR-91"
    assert form["forecast_ranges"] and not wire
    body = dict(prompt_id=form["prompt_id"], time=WHEN, forecast=dict(product="1h_3h", head=2))
    for bad in (
        dict(time="2026-06-15 12:46"),
        dict(time="2026-06-15 11:00"),
        dict(line_id="FDR-92"),
        dict(forecast=None),
    ):
        assert desk.post("/api/chat", json=body | bad).status_code == 422 and not wire
    line = desk.post("/api/chat", json=body).json()
    assert "0.6000" in line["answer"] and len(wire) == 2
    assert desk.post("/api/chat", json=body).status_code == 422 and len(wire) == 2
    change = ask(desk, "换一条线路看看", line)
    f = change["clarification"]
    assert (
        f["missing"] == ["line_id"] and f["line_source"] == "ledger" and "FDR-92" in f["line_ids"]
    )
    assert change["resume_context"] == line["context"]
    body = dict(prompt_id=f["prompt_id"], line_id="FDR-92")
    assert desk.post("/api/chat", json=body | dict(line_id="FDR-99")).status_code == 422
    other = desk.post("/api/chat", json=body).json()
    assert (
        other["context"]["line_id"] == "FDR-92"
        and other["context"]["time"] == line["context"]["time"]
    )


def test_invalid_turn_shift_and_comparison(desk):
    first = ask(desk, LINE)
    unknown = ask(desk, "换个角度呢？", first)
    assert unknown["context"] == first["context"] and unknown["clarification"]["kind"] == "rephrase"
    b = ask(desk, "那 FDR-92 呢？", unknown)
    compare = ask(desk, "和上一条线路对比一下", b)
    assert compare["analysis"]["score_delta"] == pytest.approx(-0.1)
    assert "未查询" in compare["answer"]
    for bad in ("往后推半个小时呢？", "往前推10分钟", "往后推1小时"):
        req = ask(desk, bad, b)
        assert req["outcome"] == "clarify" and req["context"] == b["context"] and not req["trace"]
    moved = ask(desk, "往后推15分钟", b)
    assert "13:00" in moved["context"]["valid_start"] and moved["context"]["head"] == 2
    prompt = ask(desk, "和上一条线路对比一下", moved)
    assert prompt["outcome"] == "clarify"
    f = prompt["clarification"]
    assert f["known"]["reference_line_id"] == "FDR-92" and "FDR-92" not in f["line_ids"]
    confirmed = desk.post("/api/chat", json=dict(prompt_id=f["prompt_id"], line_id="FDR-91")).json()
    assert confirmed["analysis"]["frame_time"] == moved["context"]["valid_start"]
    assert confirmed["effective_scope"]["line_ids"] == ["FDR-92", "FDR-91"]
    assert all(row["observation"] is None for row in confirmed["analysis"]["rows"])
    assert len(ask(desk, "用表格汇总刚才的分析", confirmed)["analysis"]["rows"]) == 2
    earlier = ask(desk, "上一帧", moved)
    assert earlier["context"]["valid_end"] == first["context"]["valid_end"]


def test_summary_and_report_scope(desk):
    a = ask(desk, JOINT)
    b = ask(desk, "那 FDR-92 呢？", a)
    c = ask(desk, "FDR-93 风险", b)
    table = ask(desk, "用表格汇总刚才的分析", c)
    rows = table["analysis"]["rows"]
    assert [r["line_id"] for r in rows] == ["FDR-91", "FDR-92", "FDR-93"]
    assert [r["observation"]["total_strokes"] if r["observation"] else None for r in rows] == [
        1,
        0,
        None,
    ]
    assert "未查询" in table["answer"] and "|0 次|" in table["answer"]
    report = ask(desk, "把刚才的结果整理成报告，回看一小时", table)
    assert report["outcome"] == "clarify" and report["model_attempts"] == 0
    f = report["clarification"]
    assert f["line_ids"] == ["FDR-91", "FDR-92", "FDR-93"]
    chosen = desk.post("/api/chat", json=dict(prompt_id=f["prompt_id"], line_id="FDR-92")).json()
    assert (
        chosen["trace"][-1]["tool"] == "build_report" and chosen["context"]["line_id"] == "FDR-92"
    )
    single = ask(desk, "把刚才的结果整理成报告", a)
    assert single["outcome"] == "answered" and single["context"]["line_id"] == "FDR-91"


def test_revalidate_before_publishing(desk, local_bundle):
    r = ask(desk, RANK)
    update_side(local_bundle, lambda i: i.update(threshold=0.82))
    result = ask(desk, REF, r)
    assert (
        result["outcome"] == "error"
        and "不一致" in result["answer"]
        and "0.82" not in result["answer"]
    )


def test_observation_form_and_cancel(desk, wire):
    f = ask(desk, "前一小时全域和走廊实况落雷次数")["clarification"]
    assert f["observation_range"]["time_role"] == "end"
    assert f["missing"] == ["line_id", "time"]
    body = dict(prompt_id=f["prompt_id"], time=WHEN, line_id="FDR-91")
    assert (
        desk.post("/api/chat", json=body | dict(time="2026-06-01 00:00")).status_code == 422
        and not wire
    )
    r = desk.post("/api/chat", json=body).json()
    assert [t["args"]["line_id"] for t in r["trace"]] == [None, "FDR-91"]
    assert "11:45" in r["effective_scope"]["start_time"]
    before = ask(desk, LINE)
    resume = ask(desk, "换一条线路看看", before)["resume_context"]
    assert ask(desk, "下一帧", {"context": resume})["context"]["line_id"] == "FDR-91"


def test_bad_date_and_metric_confirmation(desk, wire):
    for stamp in ("2026-06-31 12:45", "2026-06-01 08:00"):
        f = ask(desk, stamp + " FDR-91 风险")["clarification"]
        assert f["time_unavailable"] and "time" in f["missing"] and not wire
    q = ask(desk, WHEN + " 双头第2头 FDR-91 走廊落雷总次数")
    form = q["clarification"]
    assert form["reason"] == "confirm_metric" and form["missing"] == ["forecast"] and not wire
    result = desk.post(
        "/api/chat", json=dict(prompt_id=form["prompt_id"], forecast=dict(product="1h_3h", head=2))
    ).json()
    assert result["trace"][0]["tool"] == "query_grid_probability"
    assert result["context"]["line_id"] == "FDR-91"


def test_expired_references_and_confirmations(desk, monkeypatch, wire):
    from agent import conversation
    from realtime import clarifications

    rank = ask(desk, RANK)
    f = ask(desk, "换一条线路看看", rank)["clarification"]
    monkeypatch.setattr(conversation, "monotonic", lambda: float("inf"))
    monkeypatch.setattr(clarifications, "monotonic", lambda: float("inf"))
    stale = ask(desk, REF, rank)
    assert stale["clarification"]["reason"] == "context_unavailable"
    assert (
        desk.post("/api/chat", json=dict(prompt_id=f["prompt_id"], line_id="FDR-91")).status_code
        == 422
    )
    assert len(wire) == 2


def events(desk, **body):
    response = desk.post("/api/chat/stream", json=body)
    assert response.headers["content-type"].startswith("text/event-stream")
    entries = []
    for line in response.text.splitlines():
        if line.startswith("event: "):
            kind = line[7:]
        if line.startswith("data: "):
            entries.append((kind, json.loads(line[6:])))
    assert [e["seq"] for _, e in entries] == list(range(1, len(entries) + 1))
    return entries


def test_stream_uses_one_graph(desk, wire, monkeypatch):
    stream = events(desk, message=JOINT)
    kinds = [k for k, _ in stream]
    assert kinds[0] == "started" and kinds[-1] == "final"
    assert kinds.count("tool_started") == kinds.count("tool_finished") == 3
    assert kinds.count("verification") == 3
    assert kinds.count("model_started") == kinds.count("model_finished") == len(wire) == 4
    assert "FDR-" not in str(stream[:-1])
    result = stream[-1][1]["result"]
    assert result["outcome"] == "answered"
    change = events(desk, message="换一条线路看看", context=result["context"])
    assert len(wire) == 4
    form = change[-1][1]["result"]["clarification"]
    choice = dict(prompt_id=form["prompt_id"], line_id="FDR-92")
    assert events(desk, **choice)[-1][1]["result"]["context"]["line_id"] == "FDR-92"
    assert events(desk, **choice)[-1][0] == "error"
    assert events(desk, message=JOINT, max_iterations=1)[-1][1]["result"]["outcome"] == "limit"

    class Broken:
        def invoke(self, messages):
            raise TimeoutError("private")

    monkeypatch.setattr(DeepSeekPlanner, "bind", lambda self: Broken())
    failed = events(desk, message=LINE)
    assert "private" not in str(failed) and failed[-1][1]["result"]["outcome"] == "error"
    assert any(k == "model_finished" and not payload["ok"] for k, payload in failed)
