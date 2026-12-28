"""Exercise the current dashboard's protocol on June data with an offline model only."""

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_deepseek_desk import install_offline_model
from test_june_hindcasts import publication  # noqa: F401

from realtime.replay_gateway import app
from scripts import serve_dashboard


@pytest.fixture
def june(monkeypatch, publication):  # noqa: F811
    calls = install_offline_model(monkeypatch)
    with TestClient(app) as client:
        yield client, calls


def stream(client, **body):
    response = client.post("/api/chat", headers={"Accept": "application/x-ndjson"}, json=body)
    assert response.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in response.iter_lines()]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert [e["type"] for e in events if e["type"] in ("final", "error")] == ["final"]
    return events[-1]["result"]


def test_full_month_form_and_shift(june):
    client, calls = june
    caps = client.get("/api/capabilities").json()
    assert "month.json" in caps["sources"] and not caps["data"]["forecast_errors"]
    question = stream(client, message="FDR-05 风险怎么样？")
    form = question["clarification"]
    assert len(form["forecast_ranges"]) == 34 and not calls
    choice = dict(
        prompt_id=form["prompt_id"],
        time="2026-06-14 23:45",
        forecast={"product": "1h_24", "head": 6},
    )
    first = stream(client, **choice)
    assert first["outcome"] == "answered" and first["planner"] == "deepseek"
    assert len(calls) == first["model_attempts"] == 2
    assert client.post("/api/chat", json=choice).status_code == 422
    moved = stream(client, message="往后推半小时", context=first["context"])
    scope = moved["effective_scope"]
    assert scope["time"] == "2026-06-15T00:15:00+08:00"
    assert (scope["product"], scope["head"], scope["line_id"]) == ("1h_24", 6, "FDR-05")
    assert "FDR-05" not in str(calls) and "2026-" not in str(calls)


def test_dashboard_and_explanation_match(june):
    client, calls = june
    when = "2026-06-23T18:15:00+08:00"
    selection = dict(product="1h_24", head=1)
    frame = client.get("/api/forecast", params=dict(time=when, **selection)).json()
    digest = frame["meta"]["sidecar_sha256"]
    expected = frame["rank"][0]
    replay = dict(**selection, line_id=expected["line_id"], sidecar_sha256=digest)
    first = stream(client, message="当前帧线路风险", current_frame=when, replay=replay)
    assert first["context"]["replay_binding"]["sidecar_sha256"] == digest
    explanation = stream(client, message="它为什么风险最高？", context=first["context"])
    view = explanation["analysis"]
    assert view["sidecar_sha256"] == digest
    row = view["rows"][0]
    assert row["line_id"] == expected["line_id"]
    factors = row["factors"]
    assert expected["risk_score"] == pytest.approx(
        row["tower_prob_mean"] * factors["voltage_factor"] * factors["history_factor"]
    )
    assert "risk_score" not in str(calls) and digest not in str(calls)


def test_month_end_no_silent_wrap(june):
    client, calls = june
    first = stream(client, message="2026-06-30 23:45 起的三小时分段预测未来3–6小时 FDR-05 风险")
    assert first["outcome"] == "answered"
    before = len(calls)
    later = stream(client, message="下一帧", context=first["context"])
    assert later["clarification"]["reason"] == "shift_time"
    assert later["context"] == first["context"] and len(calls) == before


def test_local_origin_guard():
    server = FastAPI()
    serve_dashboard.protect_browser(server, 8876)

    @server.post("/probe")
    def probe():
        return {"ok": True}

    with TestClient(server, base_url="http://127.0.0.1:8876") as client:
        assert client.post("/probe", json={}).status_code == 200
        assert (
            client.post(
                "/probe", json={}, headers={"Origin": "https://example.invalid"}
            ).status_code
            == 403
        )
        assert client.post("/probe", content="{}").status_code == 403


def test_server_config(monkeypatch, tmp_path):
    monkeypatch.setattr(serve_dashboard, "ROOT", tmp_path)
    monkeypatch.setattr(serve_dashboard.os, "environ", serve_dashboard.os.environ.copy())
    for key in ("PLANNER", "MODEL", "BASE_URL", "API_KEY"):
        monkeypatch.delenv("LIGHTNING_AGENT_" + key, raising=False)
    for key in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2"):
        monkeypatch.delenv(key, raising=False)
    config = tmp_path / ".env"
    config.write_text(
        "LIGHTNING_AGENT_PLANNER=deepseek\nLIGHTNING_AGENT_MODEL=test\n"
        "LIGHTNING_AGENT_BASE_URL=https://api.deepseek.com\n"
        "LIGHTNING_AGENT_API_KEY=offline-test\n",
        encoding="utf8",
    )
    assert serve_dashboard.configure_planner("rule") == "rule"
    assert "LIGHTNING_AGENT_API_KEY" not in serve_dashboard.os.environ
    monkeypatch.setenv("LIGHTNING_AGENT_BASE_URL", "https://api.deepseek.com")
    with pytest.raises(SystemExit):
        serve_dashboard.configure_planner("deepseek")
    monkeypatch.delenv("LIGHTNING_AGENT_BASE_URL")
    assert serve_dashboard.configure_planner("deepseek") == "deepseek"


def test_real_june_observation_windows(june):
    """Check the streaming dashboard against counts independently tallied from June CSV."""
    client, calls = june
    early = [9, 6, 1, 9, 2, 4, 3, 5]
    late = [12, 10, 1, 4]
    overnight = late + [6, 6, 6, 11, 10, 3, 9, 5]
    context = {}
    for start, duration, line, end, bins in [
        ("20:15", "三", "FDR-01", "23 23:15", early + late),
        ("20:15", "两", "FDR-01", "23 22:15", early),
        ("20:15", "三", "FDR-03", "23 23:15", early + late),
        ("22:15", "一", "FDR-03", "23 23:15", late),
        ("22:15", "三", "FDR-03", "24 01:15", overnight),
        ("22:15", "三", "FDR-02", "24 01:15", overnight),
    ]:
        message = f"查询 2026-06-23 {start} 起{duration}小时全域实况落雷，并统计 {line}走廊落雷。"
        result = stream(client, message=message, context=context)
        assert result["outcome"] == "answered" and not result["is_mock"]
        assert result["planner"] == "deepseek" and calls
        context = result["context"]
        area, corridor = [step["result"]["data"] for step in result["trace"]]
        assert area["line_id"] is None and corridor["line_id"] == line
        assert (
            area["end_time"]
            == corridor["end_time"]
            == "2026-06-" + end.replace(" ", "T") + ":00+08:00"
        )
        assert [frame["count"] for frame in area["frames"]] == bins
        assert len(corridor["frames"]) == len(bins)
        assert corridor["total_strokes"] == (1 if line == "FDR-02" else 0)
        assert f"入格落雷 {sum(bins)} 次" in result["answer"]
        assert result["answer"].count("2026-06-" + end) == 2


def test_hotspots_and_other_cells_reconcile_across_windows(june):
    client, _ = june
    context = {}
    for length, total, active, other, share, pos in [
        ("5", 539, 308, 490, "9.1%", 316),
        ("三", 498, 278, 449, "9.8%", 298),
    ]:
        reply = stream(
            client,
            message=f"查询 2026-06-23 18:15 起{length}小时全域实况落雷，并统计 FDR-01 走廊落雷。",
            context=context,
        )
        assert reply["outcome"] == "answered" and not reply["is_mock"]
        context = reply["context"]
        area, line = [step["result"]["data"] for step in reply["trace"]]
        assert area["total_strokes"] == total == sum(f["count"] for f in area["frames"])
        assert area["active_cells"] == active
        assert (area["positive"], area["negative"]) == (pos, total - pos)
        assert [(c["cell_id"], c["count"]) for c in area["hotspots"]] == [
            (1029, 11),
            (2568, 11),
            (2214, 9),
            (2570, 9),
            (2571, 9),
        ]
        assert line["total_strokes"] == line["active_cells"] == 2
        assert [c["cell_id"] for c in line["hotspots"]] == [1534, 1604]
        assert (
            f"前 5 个格点共 49 次（占 {share}），其余 {active - 5} 个格点共 {other} 次，合计 {total} 次"
            in reply["answer"]
        )
        assert "全部 2 个活跃格点为 1534（1 次）、1604（1 次），合计 2 次" in reply["answer"]
    extra = stream(
        client,
        message="查询 2026-06-23 21:15 起两小时全域实况落雷，并统计 FDR-01 走廊落雷。",
        context=context,
    )
    assert "41 个活跃格点各有 1 次落雷，合计 41 次" in extra["answer"]
    assert extra["trace"][1]["result"]["data"]["total_strokes"] == 0


def test_independent_scopes_and_followups(june):
    client, calls = june
    message = "查询 2026-06-23 18:15 起三小时全域实况落雷，并统计2026-06-23 18:15 起八小时 FDR-03 走廊落雷"
    r = stream(client, message=message)
    assert r["outcome"] == "answered" and r["planner"] == "deepseek"
    area, line = [s["result"]["data"] for s in r["trace"]]
    assert (area["line_id"], len(area["frames"]), area["total_strokes"]) == (None, 12, 498)
    assert (line["line_id"], len(line["frames"]), line["total_strokes"]) == ("FDR-03", 32, 2)
    assert line["positive"] == line["negative"] == 1
    assert "2026-06-24 02:15" in r["answer"]
    assert "2026-" not in str(calls) and "FDR-" not in str(calls)
    windows = r["effective_scope"]["observation_windows"]
    assert [w["end_time"] for w in windows] == [
        "2026-06-23T21:15:00+08:00",
        "2026-06-24T02:15:00+08:00",
    ]
    for question, index in [("只看全域", 0), ("只查FDR-03", 1)]:
        answer = stream(client, message=question, context=r["context"])
        assert [s["args"] for s in answer["trace"]] == [windows[index]]
    moved = stream(client, message="往后推1小时", context=r["context"])
    assert [len(s["result"]["data"]["frames"]) for s in moved["trace"]] == [12, 32]
    changed = stream(client, message="FDR-03改成五小时", context=r["context"])
    assert len(changed["trace"]) == 1 and len(changed["trace"][0]["result"]["data"]["frames"]) == 20


def test_multi_scope_clarification_retains_both_durations(june):
    client, calls = june
    r = stream(client, message="查全域三小时和走廊八小时的落雷")
    assert r["outcome"] == "clarify" and not calls
    confirm = r["clarification"]
    assert set(confirm["missing"]) == {"time", "line_id"}
    line, time = confirm["questions"]
    assert line["key"] == "line_id" and "哪条线路" in line["question"]
    assert time["key"] == "time" and "开始时间" in time["question"]
    result = stream(
        client, prompt_id=confirm["prompt_id"], line_id="FDR-03", time="2026-06-23 18:15"
    )
    assert [len(s["result"]["data"]["frames"]) for s in result["trace"]] == [12, 32]


def test_confirm_day_offline_stream(june):
    client, calls = june
    q = "查询 2026-06-23 18:15 起3小时全域实况落雷，并统计2026-06-23 FDR-05 走廊落雷。"
    first = stream(client, message=q)
    assert not calls and not first["trace"] and first["outcome"] == "clarify"
    card = first["clarification"]
    assert "FDR-05" in card["question"] and "2026-06-23" in card["question"]
    assert "全域" in card["detail"] and "18:15–21:15" in card["detail"]
    assert len(card["options"]) == 2
    for msg, count, bins in [
        (card["options"][0]["value"], 1, 96),
        (card["options"][1]["value"], 0, 12),
        ("8:00至12:00", 0, 16),
    ]:
        r = stream(client, message=msg, context=first["context"])
        assert r["outcome"] == "answered"
        area, line = [x["result"]["data"] for x in r["trace"]]
        assert area["total_strokes"] == 498 and len(area["frames"]) == 12
        assert (
            line["line_id"] == "FDR-05"
            and line["total_strokes"] == count
            and len(line["frames"]) == bins
        )
    assert "2026-" not in str(calls) and "FDR-" not in str(calls)


@pytest.mark.parametrize(
    "query,tool",
    [
        ("研判 FDR-05 线路在2026-06-23未来3小时风险", "assess_line_risk"),
        ("生成 FDR-05 2026-06-23未来3小时预警报告，回看一小时", "build_report"),
        ("查询 FDR-05 2026-06-23未来3小时的走廊格点概率", "query_grid_probability"),
        ("2026-06-23未来3小时哪些线路需要重点值守", "rank_risk_lines"),
    ],
)
def test_forecast_date_prompts_keep_known_slots(june, query, tool):
    client, calls = june
    first = stream(client, message=query)
    assert first["outcome"] == "clarify" and not calls
    assert "2026-06-23" in first["clarification"]["question"]
    assert first["clarification"]["missing"] == ["time"]
    result = stream(client, message="18:15", context=first["context"])
    assert result["outcome"] == "answered" and result["trace"][-1]["tool"] == tool
    assert result["context"]["time"] == "2026-06-23 18:15"
    assert result["context"]["head"] == 2


def test_skipped_scope_is_not_routed_to_another_line(june):
    client, calls = june
    first = stream(
        client,
        message="查询2026-06-23 18:15起3小时全域落雷，并统计2026-06-23 FDR-05 走廊落雷，另查2026-06-23 FDR-03 走廊落雷",
    )
    a, b = first["clarification"]["questions"]
    assert a["key"] == "window:1" and "FDR-05" in a["question"]
    assert b["key"] == "window:2" and "FDR-03" in b["question"]
    assert not calls
    context = first["context"]
    area, _, other = context["observation_windows"]
    result = stream(
        client, message="全天", context=dict(context, observation_windows=[area, other])
    )
    assert [x["args"].get("line_id") for x in result["trace"]] == [None, "FDR-03"]
    partial = stream(
        client, message="重新查询实况落雷", context=dict(context, observation_windows=[area])
    )
    assert (
        len(partial["trace"]) == 1 and partial["trace"][0]["result"]["data"]["total_strokes"] == 498
    )


@pytest.mark.parametrize(
    "response, frames, end",
    [
        ("3小时", 12, "09:00"),
        ("到上午九点", 12, "09:00"),
        ("2026年6月15日8点", 8, "08:00"),
        ("90分钟", 6, "07:30"),
    ],
)
def test_corridor_never_queries_an_unconfirmed_hour(june, response, frames, end):
    client, calls = june
    start = stream(client, message="统计 FDR-05 走廊落雷。")
    prompt = stream(client, message="2026年6月15日早上6点", context=start["context"])
    for item in (start, prompt):
        assert item["outcome"] == "clarify" and not item["trace"] and not item["plan"]
        assert not item["context"].get("end_time")
    card = prompt["clarification"]
    assert card["reason"] == "duration"
    assert "06:00" in card["question"] and "FDR-05" in card["question"]
    assert card["options"] and not calls
    result = stream(client, message=response, context=prompt["context"])
    assert result["outcome"] == "answered"
    (step,) = result["trace"]
    data = step["result"]["data"]
    assert data["line_id"] == "FDR-05" and len(data["frames"]) == frames
    assert data["start_time"][11:16] == "06:00" and data["end_time"][11:16] == end
    new = stream(client, message="统计 FDR-05 走廊落雷。", context=result["context"])
    assert not new["trace"] and not new["context"].get("time")


@pytest.mark.parametrize("intent", ["联合研判", "生成预警报告"])
def test_forecast_does_not_decide_observation_length(june, intent):
    client, calls = june
    waiting = stream(client, message=f"2026-06-15 12:45 FDR-05 未来3小时{intent}")
    assert waiting["clarification"]["reason"] == "lookback"
    assert not waiting["trace"] and not calls
    confirmed = stream(client, message="回看2小时实况", context=waiting["context"])
    assert confirmed["outcome"] == "answered"
    assert confirmed["context"]["valid_end"][11:16] == "15:45"
    if intent == "联合研判":
        assert confirmed["trace"][0]["result"]["data"]["start_time"][11:16] == "10:45"
    else:
        assert confirmed["trace"][-1]["args"]["lookback_minutes"] == 120


def test_duration_validation_and_next_day(june):
    client, calls = june
    first = stream(client, message="查2026-06-23 22:15全域落雷")
    invalid = stream(client, message="到01:15", context=first["context"])
    assert not calls and not first["trace"] and not invalid["trace"]
    assert "次日" in invalid["clarification"]["question"]
    later = stream(client, message="至次日01:15", context=invalid["context"])
    assert len(later["trace"][0]["result"]["data"]["frames"]) == 12


def test_explicit_new_risk_does_not_reuse_last_forecast(june):
    client, _ = june
    first = stream(client, message="2026-06-23 18:15 FDR-05 未来3小时风险")
    second = stream(client, message="查询2026-06-23 19:15 FDR-03线路风险", context=first["context"])
    assert not second["trace"] and "forecast" in second["clarification"]["missing"]
    anchored = stream(client, message="2026-06-23 18:17 FDR-03 未来3小时风险")
    assert not anchored["trace"] and "15 分钟" in anchored["clarification"]["question"]
    answer = stream(client, message="18:30", context=anchored["context"])
    assert answer["context"]["valid_start"][11:16] == "18:30"


def test_corridor_reply_changes_end_only(june):
    client, calls = june

    def ask(message, previous=None):
        return stream(client, message=message, context=previous["context"] if previous else {})

    first = ask("统计 FDR-05 走廊落雷")
    pending = ask("2026-06-01 00:00", first)
    assert pending["clarification"]["reason"] == "duration"
    failed = ask("到第二天", pending)
    assert not failed["trace"] and not calls
    assert "2026-06-02" in failed["clarification"]["question"]
    for phrase, prev, end, count, frames in [
        ("到第二天早上6点", pending, "02", 124, 120),
        ("早上六点", failed, "02", 124, 120),
        ("到当天早上6点", failed, "01", 0, 24),
        ("到早上6点", pending, "01", 0, 24),
        ("一天6小时", pending, "02", 124, 120),
    ]:
        reply = ask(phrase, prev)
        assert reply["outcome"] == "answered", reply["answer"]
        data = reply["trace"][0]["result"]["data"]
        assert data["start_time"] == "2026-06-01T00:00:00+08:00"
        assert data["end_time"] == f"2026-06-{end}T06:00:00+08:00"
        assert data["line_id"] == "FDR-05" and data["total_strokes"] == count
        assert len(data["frames"]) == frames and sum(f["count"] for f in data["frames"]) == count
        if count:
            assert (data["positive"], data["negative"]) == (34, 90)
    correction = ask("改到当天早上6点", reply)
    assert correction["context"]["start_time"] == "2026-06-01T00:00:00+08:00"
    assert correction["context"]["end_time"] == "2026-06-01T06:00:00+08:00"


def test_month_and_partial_days(june):
    client, _ = june

    def ask(message, previous=None):
        return stream(client, message=message, context=previous["context"] if previous else {})

    result = ask("查询2026年6月1日至6月30日全域和FDR-05走廊落雷")
    assert result["outcome"] == "answered", result["answer"]
    for step, count in zip(result["trace"], [372914, 1614], strict=True):
        data = step["result"]["data"]
        assert data["end_time"] == "2026-07-01T00:00:00+08:00"
        assert len(data["frames"]) == 2880
        assert sum(f["count"] for f in data["frames"]) == data["total_strokes"] == count
    short = ask("到第二天早上六点", result)
    assert [s["result"]["data"]["total_strokes"] for s in short["trace"]] == [49259, 124]
    pending = ask("统计 FDR-05 走廊三天落雷")
    assert pending["context"]["observation_minutes"] == 4320
    done = ask("2026-06-01 00:00", pending)
    assert done["trace"][0]["result"]["data"]["total_strokes"] == 211
    pending = ask("查2026-06-30 00:00开始全域实况落雷")
    invalid = ask("到次日早上6点", pending)
    assert not invalid["trace"] and invalid["clarification"]["reason"] == "duration"
    valid = ask("到次日零点", invalid)
    assert valid["context"]["end_time"] == "2026-07-01T00:00:00+08:00"


def test_midnight_corridor_actual_data_and_correction(june):
    client, calls = june

    def ask(text, prior=None):
        return stream(client, message=text, context=prior["context"] if prior else {})

    start = ask("统计 FDR-05 走廊落雷。")
    pending = ask("2026-06-01 00:00", start)
    day = ask("到6月5号", pending)
    invalid = ask("到6月5号24:01", pending)
    assert not calls and not invalid["trace"] and "24:00" in invalid["clarification"]["question"]
    for phrase, previous in [
        ("到6月5号24:00", pending),
        ("2026-06-05 24:00", pending),
        ("24:00", day),
        ("24:00", invalid),
    ]:
        reply = ask(phrase, previous)
        assert reply["outcome"] == "answered"
        data = reply["trace"][0]["result"]["data"]
        assert data["line_id"] == "FDR-05"
        assert data["start_time"] == "2026-06-01T00:00:00+08:00"
        assert data["end_time"] == "2026-06-06T00:00:00+08:00"
        assert (data["total_strokes"], data["positive"], data["negative"]) == (248, 102, 146)
        assert len(data["frames"]) == 480
        assert [sum(f["count"] for f in data["frames"][i : i + 96]) for i in range(0, 480, 96)] == [
            124,
            83,
            4,
            37,
            0,
        ]
    area = ask("查询2026-06-01 00:00到6月5号24:00全域落雷")
    assert area["trace"][0]["result"]["data"]["total_strokes"] == 120878
    changed = ask("改到6月5日08:00", area)
    assert changed["trace"][0]["result"]["data"]["total_strokes"] == 120632
    last = ask("查询2026-06-30 23:45至24:00全域落雷")
    assert last["context"]["end_time"] == "2026-07-01T00:00:00+08:00"


def test_midnight_forecast_issue_and_lookback(june):
    client, _ = june
    q = "结合起报前两天实况，研判 FDR-05 在2026-06-05 24:00起的短临预测未来3小时雷电风险"
    reply = stream(client, message=q)
    assert reply["outcome"] == "answered"
    assert reply["context"]["time"] == "2026-06-06 00:00"
    assert reply["trace"][0]["result"]["data"]["end_time"] == "2026-06-06T00:00:00+08:00"
    assert reply["context"]["valid_end"] == "2026-06-06T03:00:00+08:00"


def test_explain_missing_start_without_replaying_previous_answer(june):
    client, calls = june

    def ask(message, prev=None):
        return stream(client, message=message, context=prev["context"] if prev else {})

    old = ask("查2026-06-23 18:15起3小时全域实况落雷，并统计FDR-05走廊落雷")
    before = len(calls)
    pending = ask(
        "查询 2026-06-23 18:15 起3小时全域实况落雷，并统计2026年6月1号到6月5号早上8点 FDR-05 走廊落雷。",
        old,
    )
    for phrase in (None, "哪个时间不充分", "是全域还是FDR-05的时间不清楚？", "查历史落雷"):
        if phrase:
            pending = ask(phrase, pending)
        assert pending["outcome"] == "clarify" and not pending["trace"] and not pending["plan"]
        assert len(calls) == before
        card = pending["clarification"]
        assert card["reason"] == "calendar_scope"
        assert all(
            s in card["question"] for s in ("FDR-05", "2026-06-01", "开始", "2026-06-05 08:00")
        )
        assert "全域 2026-06-23 18:15–21:15" in card["detail"]
        assert card["options"][0]["value"] == "00:00"
        assert "time" not in pending["context"]["observation_windows"][1]
    for reply in ["零点", card["options"][0]["value"], "6月1号早上6点开始"]:
        result = ask(reply, pending)
        assert result["outcome"] == "answered"
        area, line = [s["result"]["data"] for s in result["trace"]]
        assert (area["total_strokes"], len(area["frames"])) == (498, 12)
        assert (
            area["start_time"] == "2026-06-23T18:15:00+08:00"
            and area["end_time"] == "2026-06-23T21:15:00+08:00"
        )
        assert line["end_time"] == "2026-06-05T08:00:00+08:00"
        assert line["start_time"] == (
            "2026-06-01T06:00:00+08:00" if "早上" in reply else "2026-06-01T00:00:00+08:00"
        )
        assert line["line_id"] == "FDR-05" and line["total_strokes"] == 248
        assert len(line["frames"]) == (392 if "早上" in reply else 416)
    broken = ask(
        "查询2026-06-23 18:15起3小时全域落雷，并统计2026-06-01 12:99至6月5号24:01 FDR-05走廊落雷",
        old,
    )
    assert not broken["trace"] and not broken["context"].get("start_time")
    again = ask("查历史落雷", broken)
    assert again["outcome"] == "clarify" and not again["trace"]


def test_revise_observation_end_recounts_actual_millisecond_boundary(june):
    client, calls = june

    def ask(message, previous=None):
        return stream(client, message=message, context=previous["context"] if previous else {})

    base = ask(
        "查询 2026-06-23 18:15 起3小时全域实况落雷，并统计 2026年6月1号到2026年6月5号FDR-01 走廊落雷。"
    )
    area, corridor = [s["result"]["data"] for s in base["trace"]]
    assert area["total_strokes"] == 498 and len(area["frames"]) == 12
    assert len(corridor["frames"]) == 480
    changed = ask("可不可以将上面的统计改成FDR-01 走廊落雷到6月5号早上8点", base)
    assert changed["outcome"] == "answered"
    assert changed["trace"][0]["result"]["data"] == area
    data = changed["trace"][1]["result"]["data"]
    assert data["start_time"] == "2026-06-01T00:00:00+08:00"
    assert data["end_time"] == "2026-06-05T08:00:00+08:00"
    assert (len(data["frames"]), data["total_strokes"], data["positive"], data["negative"]) == (
        416,
        385,
        208,
        177,
    )
    for stamp, count in [("03:18:14.958", 384), ("03:18:14.959", 384), ("03:18:14.960", 385)]:
        reply = ask("只查FDR-01走廊落雷到2026-06-05 " + stamp, changed)
        assert len(reply["trace"]) == 1
        evidence = reply["trace"][0]["result"]["data"]
        assert evidence["total_strokes"] == count == sum(f["count"] for f in evidence["frames"])
    later = ask("FDR-01开始时间改为6月1日8点", changed)
    line = later["trace"][1]["result"]["data"]
    assert len(line["frames"]) == 384 and line["end_time"] == data["end_time"]
    for query, reason, answer in [
        ("截止时间改到6月5号8点", "edit_scope", "第2项"),
        ("FDR-01截止到早上八点", "edit_day", "6月5号"),
        ("FDR-01截止到6月5号", "calendar_scope", "早上8点"),
    ]:
        before = len(calls)
        pending = ask(query, base)
        assert not pending["trace"] and len(calls) == before
        assert pending["clarification"]["reason"] == reason
        result = ask(answer, pending)
        assert result["trace"][1]["result"]["data"] == data


JOINT_QUERY, DUTY_QUERY, MORNING_REPLY = [
    "结合起报前3小时实况落雷与格点概率，研判 FDR-01 线路在 2026-06-23 18:15 起的短临预测未来3小时雷电风险。",
    "短临预测未来3小时中，哪些线路需要重点值守？",
    "我要的是从早上8点开始的",
]


def test_new_duty_request_must_confirm_issue_before_any_dispatch(june):
    client, calls = june
    first = stream(client, message=JOINT_QUERY)
    assert first["outcome"] == "answered" and len(first["trace"]) == 3
    before = len(calls)
    pending = stream(client, message=DUTY_QUERY, context=first["context"])
    assert pending["outcome"] == "clarify" and not pending["trace"] and not pending["plan"]
    assert before == len(calls) and pending["model_attempts"] == 0
    form = pending["clarification"]
    assert form["missing"] == ["time"] and "全网" in form["question"]
    assert "2026-06-23" in form["detail"] and "未来3小时" in form["detail"]
    assert form["options"][0]["value"] == "2026-06-23 18:15"
    assert not any(
        pending["context"].get(k)
        for k in (
            "time",
            "line_id",
            "observation_minutes",
            "valid_start",
            "valid_end",
            "result_limit",
        )
    )
    result = stream(client, message=MORNING_REPLY, context=pending["context"])
    assert result["outcome"] == "answered"
    (step,) = result["trace"]
    assert step["tool"] == "rank_risk_lines" and "line_id" not in step["args"]
    data = step["result"]["data"]
    assert data["valid_start"] == "2026-06-23T08:00:00+08:00"
    assert data["valid_end"] == "2026-06-23T11:00:00+08:00"
    assert data["rank"][0]["line_id"] == "FDR-07"
    assert data["rank"][0]["risk_score"] == pytest.approx(0.0510, abs=0.00005)
    assert "suggested_time" not in result["context"]
    later = stream(client, message="我要的是从下午两点开始的", context=result["context"])
    assert later["context"]["time"] == "2026-06-23 14:00"
    assert later["context"]["valid_end"][11:16] == "17:00"
    same = stream(client, message="沿用上次起报时间", context=pending["context"])
    assert same["context"]["time"] == "2026-06-23 18:15"
    assert same["trace"][0]["result"]["data"]["rank"][0]["line_id"] == "FDR-10"


@pytest.mark.parametrize(
    "query,intent",
    [
        ("哪些线路需要重点值守？", "rank"),
        ("短临预测未来3小时中，哪些线路需要重点值守呢？", "rank"),
        ("全网风险排名", "rank"),
        ("未来3小时风险最高的是哪条线路？", "rank"),
        ("FDR-05 未来3小时风险如何？", "line"),
        ("未来3小时全域格点概率", "grid"),
        ("未来3小时预测校验", "grid"),
        ("FDR-02 未来1小时联合研判", "joint"),
        ("为 FDR-03 生成未来3小时预警报告", "report"),
        ("查询历史落雷", "lightning"),
        ("统计全域实况落雷", "lightning"),
    ],
)
def test_fresh_question_does_not_inherit_prior_slots(june, query, intent):
    client, calls = june
    prior = dict(
        intent="joint",
        time="2026-06-23 18:15",
        line_id="FDR-01",
        product="1h_24",
        head=6,
        observation_minutes=-180,
        result_limit=2,
    )
    res = stream(client, message=query, context=prior)
    assert not calls and not res["trace"] and res["outcome"] == "clarify"
    ctx = res["context"]
    assert ctx["intent"] == intent and "time" in res["clarification"]["missing"]
    assert not ctx.get("time") and not ctx.get("result_limit")
    assert ctx.get("line_id") != "FDR-01" and ctx.get("head") != 6
    assert not ctx.get("observation_minutes")


def test_new_line_measure_request_does_not_inherit_forecast_slots(june):
    client, calls = june
    prior = {
        "intent": "line",
        "line_id": "FDR-03",
        "time": "2026-06-15 18:45",
        "product": "1h_3h",
        "head": 2,
        "valid_start": "2026-06-15T18:45:00+08:00",
        "valid_end": "2026-06-15T21:45:00+08:00",
    }
    result = stream(
        client,
        message="FDR 01线路有哪些防雷措施建议？",
        context=prior,
    )
    assert result["outcome"] == "answered" and result["trace"]
    assert result["context"]["line_id"] == "FDR-01"
    assert not result["context"].get("time")
    assert not result["context"].get("product")
    assert not result["context"].get("head")
    assert "2026-06-15 18:45" not in result["answer"]


@pytest.mark.parametrize(
    "query",
    [
        "查询 2026-06-23 18:15 起3小时 FDR-05 走廊落雷，同时给我FDR-03 线路在 2026-06-21 18:45 起的短临预测未来3小时雷电风险，并帮我生成FDR-03的防雷措施建议和预警报告。",
        "FDR-03 线路在 2026-06-21 18:45 起短临预测未来3小时雷电风险，生成措施与预警报告；同时查询 2026-06-23 18:15 起3小时 FDR-05 走廊落雷。",
    ],
)
def test_mixed_history_forecast_measures_report_keeps_every_task(june, query):
    client, _ = june
    pending = stream(client, message=query)
    assert pending["outcome"] == "clarify" and not pending["trace"]
    assert pending["clarification"]["reason"] == "lookback"
    assert pending["context"]["composite_request"]["history_line"] == "FDR-05"
    assert pending["context"]["composite_request"]["forecast_line"] == "FDR-03"

    result = stream(client, message="3小时", context=pending["context"])
    assert result["outcome"] == "answered"
    assert [row["tool"] for row in result["trace"]] == [
        "query_lightning",
        "assess_line_risk",
        "search_measures",
        "get_data_capabilities",
        "build_report",
    ]
    observed = result["trace"][0]["args"]
    assert observed["line_id"] == "FDR-05"
    assert observed["start_time"].startswith("2026-06-23T18:15")
    assert observed["end_time"].startswith("2026-06-23T21:15")
    assert result["trace"][1]["args"]["line_id"] == "FDR-03"
    assert result["trace"][2]["args"]["line_id"] == "FDR-03"
    assert result["trace"][-1]["args"]["lookback_minutes"] == 180
    assert "FDR-05 走廊实况落雷" in result["answer"]
    assert "FDR-03 短临风险" in result["answer"]
    assert "防雷措施建议" in result["answer"] and "FDR-03 雷电预警报告" in result["answer"]


def test_mixed_same_line_tasks_keep_distinct_observation_and_report_windows(june):
    client, _ = june
    query = (
        "查询 FDR-05 线路 2026-06-23 18:15 起3小时实况落雷；同时查 FDR-05 线路在 "
        "2026-06-23 18:15 起短临预测未来3小时风险，给措施并生成报告，起报前回看1小时。"
    )
    result = stream(client, message=query)
    assert result["outcome"] == "answered"
    assert [row["tool"] for row in result["trace"]] == [
        "query_lightning",
        "assess_line_risk",
        "search_measures",
        "get_data_capabilities",
        "build_report",
    ]
    assert result["trace"][0]["args"]["start_time"].startswith("2026-06-23T18:15")
    assert result["trace"][0]["args"]["end_time"].startswith("2026-06-23T21:15")
    assert result["trace"][-1]["args"]["lookback_minutes"] == 60
    assert "FDR-05 走廊实况落雷" in result["answer"]
    assert "FDR-05 短临风险" in result["answer"]


def test_issue_suggestion_requires_explicit_selection(june):
    client, calls = june
    first = stream(client, message=DUTY_QUERY)
    assert not calls and "suggested_time" not in first["context"]
    clock = stream(client, message=MORNING_REPLY, context=first["context"])
    assert not clock["trace"] and clock["context"]["issue_clock"] == "08:00"
    assert "08:00" in clock["clarification"]["question"]
    dated = stream(client, message="2026年6月23号", context=clock["context"])
    assert dated["context"]["time"] == "2026-06-23 08:00"
    for message, expected in [
        ("从当天早上八点半开始", "2026-06-23 08:30"),
        ("改到6月24号早上8点", "2026-06-24 08:00"),
        ("换到次日凌晨零点", "2026-06-24 00:00"),
    ]:
        changed = stream(client, message=message, context=dated["context"])
        assert changed["context"]["time"] == expected and changed["outcome"] == "answered"
    bad = stream(client, message="我要的是从早上8点07分开始的", context=dated["context"])
    assert not bad["trace"] and bad["clarification"]["reason"] == "unaligned"
    explicit = stream(
        client,
        message="沿用刚才起报时间，未来3小时哪些线路需要重点值守？",
        context=dated["context"],
    )
    assert explicit["context"]["time"] == "2026-06-23 08:00" and explicit["outcome"] == "answered"


def test_no_reuse_without_permission_or_implicit_clock_on_day_change(june):
    client, calls = june
    prior = dict(intent="rank", time="2026-06-23 18:15", product="1h_3h", head=2)
    rejected = stream(
        client, message="不要沿用上次的时间，未来3小时哪些线路需要重点值守？", context=prior
    )
    assert not rejected["trace"] and not rejected["context"].get("suggested_time")
    pending = stream(client, message=DUTY_QUERY, context=prior)
    explain = stream(client, message="还缺哪个时间？", context=pending["context"])
    assert explain["context"]["intent"] == "rank" and "起报" in explain["clarification"]["question"]
    changed = stream(client, message="6月24号", context=explain["context"])
    assert not calls and changed["context"]["issue_day"] == "2026-06-24"
    assert not changed["context"].get("time") and not changed["context"].get("suggested_time")
    confirmed = stream(client, message=MORNING_REPLY, context=changed["context"])
    assert confirmed["context"]["time"] == "2026-06-24 08:00"
