"""Mixed feeder roles and multi-round slot isolation, verified through the local gateway."""

from io import BytesIO
from itertools import product
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from test_june_hindcasts import publication  # noqa: F401

from agent.conversation import Memory, plan_turn
from realtime.replay_gateway import Context, Question, ReportRequest, download_report, respond

QUESTION = "查询FDR-05 走廊实况落雷，同时研判 FDR-01 线路的雷电风险，并给出防雷措施、生成预警报告。"
ISSUE = "2026-06-23 18:15"
TOOLS = [
    "query_lightning",
    "assess_line_risk",
    "search_measures",
    "get_data_capabilities",
    "build_report",
]


@pytest.fixture(autouse=True)
def local_source(monkeypatch, publication):  # noqa: F811
    from pathlib import Path

    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "local")
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(Path("02_原始数据").resolve()))


def ask(message, context=None):
    return respond(Question(message=message, context=Context.model_validate(context or {})))


def test_original_question_requires_independent_history_after_six_hour_lookback():
    result = ask(
        QUESTION,
        {
            "intent": "line",
            "line_id": "FDR-10",
            "time": ISSUE,
            "product": "1h_24",
            "head": 6,
            "observation_minutes": -90,
        },
    )
    assert result["outcome"] == "clarify" and not result["trace"]
    assert "FDR-01" in result["clarification"]["question"]
    assert "FDR-01" in result["clarification"]["detail"]
    assert "FDR-05" in result["clarification"]["detail"]
    assert result["clarification"]["questions"][0]["options"][0]["value"] == ISSUE

    result = ask(ISSUE, result["context"])
    assert result["outcome"] == "clarify" and result["clarification"]["reason"] == "missing_fields"
    assert "FDR-01" in result["clarification"]["question"]
    assert result["context"]["line_id"] == "FDR-01" and not result["trace"]

    result = ask("短临预测未来3小时", result["context"])
    assert result["outcome"] == "clarify" and result["clarification"]["reason"] == "lookback"
    assert result["clarification"]["question"].startswith("FDR-01 ")
    assert "FDR-05" in result["clarification"]["detail"]

    result = ask("起报前6小时", result["context"])
    assert result["outcome"] == "clarify" and not result["trace"] and not result["plan"]
    assert "FDR-05" in result["clarification"]["question"]
    assert "observation_range" in result["clarification"]
    assert all(
        not result["context"].get(k)
        for k in ("time", "start_time", "end_time", "observation_minutes")
    )
    result = ask("2026-06-15 11:45", result["context"])
    assert result["clarification"]["reason"] == "duration" and not result["trace"]
    result = ask("1小时", result["context"])
    assert result["outcome"] == "answered", result["answer"]
    assert [row["tool"] for row in result["trace"]] == TOOLS
    observed, risk, measures, _, report = result["trace"]
    assert observed["args"] == dict(
        line_id="FDR-05",
        start_time="2026-06-15T11:45:00+08:00",
        end_time="2026-06-15T12:45:00+08:00",
    )
    assert observed["result"]["data"]["total_strokes"] == 13
    assert (
        risk["args"]["line_id"]
        == measures["args"]["line_id"]
        == report["args"]["line_id"]
        == "FDR-01"
    )
    assert risk["args"]["time"] == "2026-06-23T18:15:00+08:00"
    assert risk["args"]["forecast"] == {"product": "1h_3h", "head": 2}
    assert measures["args"]["lookback_minutes"] == report["args"]["lookback_minutes"] == 360
    assert "composite_request" not in result["context"]
    assert result["effective_scope"]["observation_windows"] == [observed["args"]]
    assert risk["result"]["data"]["risk_score"] == pytest.approx(0.0741, abs=0.00005)
    assert "全网 雷电预警报告" not in result["answer"]
    assert "所选线路对比" not in result["answer"]
    for heading in (
        "FDR-05 走廊实况落雷",
        "FDR-01 短临风险",
        "FDR-01 防雷措施建议",
        "FDR-01 雷电预警报告",
    ):
        assert heading in result["answer"]
    req = ReportRequest(
        **report["args"], report_id=report["result"]["data"]["report_id"], is_mock=False
    )
    with ZipFile(BytesIO(download_report(req).body)) as archive:
        xml = ElementTree.fromstring(archive.read("word/document.xml"))
        assert "FDR-01 雷电预警报告" in "".join(xml.itertext())

    fresh = ask("查询FDR-03 走廊实况落雷", result["context"])
    assert fresh["outcome"] == "clarify" and fresh["context"]["line_id"] == "FDR-03"
    assert not fresh["context"].get("time") and "composite_request" not in fresh["context"]


def test_explicit_history_window_wins_over_report_lookback():
    result = ask(
        "查询 FDR-05 走廊在 2026-06-15 11:45 起1小时实况落雷，同时研判 FDR-01 线路在 "
        + ISSUE
        + " 起短临预测未来3小时，给出防雷措施并生成报告"
    )
    assert result["outcome"] == "clarify" and result["clarification"]["reason"] == "lookback"
    result = ask("起报前3小时", result["context"])
    assert result["outcome"] == "answered", result["answer"]
    assert [r["tool"] for r in result["trace"]] == TOOLS
    assert result["trace"][0]["args"]["start_time"] == "2026-06-15T11:45:00+08:00"
    assert result["trace"][0]["args"]["end_time"] == "2026-06-15T12:45:00+08:00"
    assert result["trace"][-1]["args"]["time"] == "2026-06-23T18:15:00+08:00"


def test_previous_time_is_only_an_offer_and_does_not_restore_previous_product():
    prior = {
        "intent": "line",
        "line_id": "FDR-10",
        "time": ISSUE,
        "product": "1h_24",
        "head": 6,
        "observation_minutes": -90,
    }
    result = ask(QUESTION, prior)
    assert result["clarification"]["questions"][0]["options"][0]["value"] == ISSUE
    assert not result["context"].get("product") and not result["context"].get("time")
    result = ask("沿用上次起报时间", result["context"])
    assert result["context"]["time"] == ISSUE and not result["context"].get("product")
    assert result["clarification"]["question"].startswith("FDR-01 ")
    result = ask("短临预测未来3小时", result["context"])
    result = ask("回看3小时", result["context"])
    assert result["outcome"] == "clarify" and not result["trace"]
    assert result["context"]["line_id"] == "FDR-05"
    result = ask("2026-06-23 15:15 到 18:15", result["context"])
    assert result["outcome"] == "answered"
    assert result["trace"][0]["args"]["start_time"] == "2026-06-23T15:15:00+08:00"


def test_measures_and_risk_without_report_do_not_ask_for_report_lookback():
    result = ask(
        "查询 2026-06-23 18:15 起3小时 FDR-05 走廊实况，同时研判 FDR-01 线路在 "
        + ISSUE
        + " 起短临预测未来3小时风险，并给出防雷措施"
    )
    assert result["outcome"] == "answered"
    assert [row["tool"] for row in result["trace"]] == [
        "query_lightning",
        "assess_line_risk",
        "search_measures",
    ]
    assert "FDR-05 走廊实况落雷" in result["answer"]
    assert "FDR-01 短临风险" in result["answer"]
    assert "FDR-01 防雷措施建议" in result["answer"]
    assert "预警报告需要" not in result["answer"]


def test_reversed_clauses_and_repeated_report_line():
    result = ask(
        "FDR-03 线路在 2026-06-21 18:45 起短临预测未来3小时雷电风险，生成FDR-03的防雷措施建议和预警报告；"
        "同时查询 2026-06-23 18:15 起3小时 FDR-05 走廊落雷"
    )
    assert result["outcome"] == "clarify" and result["trace"] == []
    assert result["context"]["composite_request"]["history_line"] == "FDR-05"
    assert result["context"]["composite_request"]["forecast_line"] == "FDR-03"
    assert result["clarification"]["reason"] == "lookback"
    result = ask("回看1小时", result["context"])
    assert result["outcome"] == "answered", result["answer"]
    assert result["trace"][0]["args"]["line_id"] == "FDR-05"
    assert result["trace"][1]["args"]["line_id"] == "FDR-03"


@pytest.mark.parametrize(
    "window,product,head",
    [
        ("短临预测未来1小时", "1h_3h", 1),
        ("短临预测未来3小时", "1h_3h", 2),
        ("逐小时预测第6小时", "1h_24", 6),
        ("三小时分段预测未来3–6小时", "3h_8", 2),
    ],
)
def test_forecast_products_stay_bound_to_risk_line(window, product, head):
    result = ask(
        f"查 2026-06-19 23:30 起1小时 FDR-05 走廊实况，同时研判FDR-01在{ISSUE}起{window}风险并生成报告"
    )
    assert result["outcome"] == "clarify" and result["clarification"]["reason"] == "lookback"
    result = ask("起报前1小时", result["context"])
    assert result["outcome"] == "answered", result["answer"]
    history, risk = result["trace"][:2]
    assert history["args"]["end_time"] == "2026-06-20T00:30:00+08:00"
    assert risk["args"]["time"] == "2026-06-23T18:15:00+08:00"
    assert risk["args"]["forecast"] == {"product": product, "head": head}


@pytest.mark.parametrize(
    "question",
    [
        QUESTION.replace("FDR-05", "FDR-99"),
        QUESTION.replace("FDR-01", "FDR-99"),
        QUESTION.replace("生成预警报告", "为 FDR-03 生成预警报告"),
        "查询 FDR-05 和 FDR-01 的实况落雷，同时研判 FDR-03 风险并生成报告",
    ],
)
def test_conflicting_lines_do_not_fall_through_to_network_batch(question):
    result = ask(question)
    assert result["outcome"] == "clarify" and not result["trace"]
    assert "batch_lines" not in result["context"]
    assert result["clarification"]["reason"] in ("multiple", "missing_fields")


def test_invalid_forecast_does_not_run_and_fresh_question_discards_pending_scope():
    result = ask(QUESTION)
    result = ask(ISSUE, result["context"])
    result = ask("未来2小时", result["context"])
    assert result["outcome"] == "refused"
    assert [row["tool"] for row in result["trace"]] == ["get_data_capabilities"]
    result = ask(QUESTION + " 起报时间 " + ISSUE + "，未来3小时", {})
    assert result["outcome"] == "clarify" and result["trace"] == []
    result = ask("回看900小时", result["context"])
    assert result["outcome"] == "clarify" and not result["trace"]
    result = ask("重新查询 2026-06-15 11:45 起1小时全域落雷", result["context"])
    assert result["outcome"] == "answered" and result["trace"][0]["args"]["line_id"] is None
    assert "composite_request" not in result["context"]


def advance(text, ctx=None):
    prior = Context.model_validate(ctx or {}).model_dump(exclude_none=True, exclude_defaults=True)
    return plan_turn(text, prior, None, Memory())


@pytest.mark.parametrize(
    "reverse,begin,duration,issue,lead,lookback", list(product([False, True], repeat=6))
)
def test_independent_slots(reverse, begin, duration, issue, lead, lookback):
    observed = f"查询 FDR-05 走廊实况落雷 {'2026-06-15 11:45' if begin else ''} {'起1小时' if duration else ''}"
    predicted = (
        f"研判 FDR-01 线路 {'2026-06-23 18:15' if issue else ''} {'短临预测未来3小时' if lead else ''} 雷电风险，"
        f"给出防雷措施并生成预警报告 {'起报前90分钟' if lookback else ''}"
    )
    pair = [observed, predicted]
    if reverse:
        pair.reverse()
    plan = advance("，同时".join(pair))
    for known, reply, line in [
        (issue, "2026-06-23 18:15", "FDR-01"),
        (lead, "短临预测未来3小时", "FDR-01"),
        (lookback, "回看90分钟", "FDR-01"),
        (begin, "2026-06-15 11:45", "FDR-05"),
        (duration, "1小时", "FDR-05"),
    ]:
        if known:
            continue
        assert plan.prompt and not plan.steps and plan.context["line_id"] == line, plan
        plan = advance(reply, plan.context)
    assert [name for name, _ in plan.steps] == TOOLS, plan
    obs = plan.steps[0][1]
    assert obs == dict(
        line_id="FDR-05",
        start_time="2026-06-15T11:45:00+08:00",
        end_time="2026-06-15T12:45:00+08:00",
    )
    risk = plan.steps[1][1]
    assert risk["time"] == "2026-06-23T18:15:00+08:00" and risk["line_id"] == "FDR-01"
    assert plan.steps[-1][1] == dict(risk, lookback_minutes=90)


def test_fixed_quick_fill_requires_only_report_lookback():
    result = ask(
        "查询 2026-06-23 18:15 起3小时 FDR-05 走廊实况落雷，同时研判 FDR-01 线路在 2026-06-23 18:15 起的短临预测未来3小时 的雷电风险，并给出防雷措施、生成预警报告。"
    )
    assert result["clarification"]["reason"] == "lookback" and not result["trace"]
    result = ask("起报前6小时", result["context"])
    assert result["outcome"] == "answered"
    assert result["trace"][0]["args"] == dict(
        line_id="FDR-05",
        start_time="2026-06-23T18:15:00+08:00",
        end_time="2026-06-23T21:15:00+08:00",
    )
    assert result["trace"][-1]["args"]["lookback_minutes"] == 360


@pytest.mark.parametrize(
    "question,replies,tool,target",
    [
        ("查 FDR-07 实况，同时查全网风险排行", [ISSUE, "未来3小时"], "rank_risk_lines", None),
        (
            "查 FDR-07 实况，同时查格点 1673 落雷概率",
            [ISSUE, "逐小时预测第6小时"],
            "query_grid_probability",
            None,
        ),
        (
            "查 FDR-07 实况，同时预测 FDR-03 走廊未来3小时落雷概率",
            [ISSUE],
            "query_grid_probability",
            "FDR-03",
        ),
        ("查 FDR-07 实况，给出 FDR-01 防雷措施", [], "search_measures", "FDR-01"),
        (
            "查 FDR-07 实况，生成 FDR-02 预警报告",
            [ISSUE, "未来3小时", "回看1小时"],
            "build_report",
            "FDR-02",
        ),
        (
            "查 FDR-07 实况，研判 FDR-07 风险并生成报告",
            [ISSUE, "未来3小时", "回看6小时"],
            "build_report",
            "FDR-07",
        ),
        (
            "查全域落雷，同时研判 FDR-01 风险并生成报告",
            [ISSUE, "未来3小时", "回看6小时"],
            "build_report",
            "FDR-01",
        ),
    ],
)
def test_task_variants_retain_history_through_gateway(question, replies, tool, target):
    r = ask(question)
    for reply in replies:
        assert r["outcome"] == "clarify" and not r["trace"]
        r = ask(reply, r["context"])
    assert r["outcome"] == "clarify" and not r["trace"]
    assert "observation_range" in r["clarification"]
    assert not r["context"].get("time")
    r = ask("2026-06-15 11:45 起1小时", r["context"])
    assert r["outcome"] == "answered", r["answer"]
    history, last = r["trace"][0], r["trace"][-1]
    assert history["tool"] == "query_lightning"
    assert history["args"]["line_id"] == (None if "全域" in question else "FDR-07")
    assert last["tool"] == tool and last["args"].get("line_id") == target
    if "格点 1673" in question:
        assert last["args"]["cell_id"] == 1673


def test_out_of_bounds_history_does_not_replace_confirmed_forecast():
    p = advance(QUESTION + " 起报时间 " + ISSUE + "，未来3小时，起报前6小时")
    for reply in ["2026-06-30 23:45 起两小时", "2026-06-15 11:45"]:
        assert not p.steps and p.context["composite_request"]["stage"] == "history"
        p = advance(reply, p.context)
    assert not p.steps and p.prompt_reason == "duration"
    p = advance("到12:45", p.context)
    assert p.steps[0][1]["end_time"].startswith("2026-06-15T12:45")
    assert p.steps[-1][1]["lookback_minutes"] == 360
