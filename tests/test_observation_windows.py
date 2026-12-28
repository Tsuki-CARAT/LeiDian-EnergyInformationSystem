"""Timeline regression: test the planner, the local desk, its evidence and exported report."""

from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from test_local_forecasts import bundle  # noqa: F401

from agent.data_provider import ToolInputError, parse_time
from agent.planner import make_plan
from realtime.replay_gateway import app

STAMP = "2026-06-23 20:15"


@pytest.mark.parametrize(
    "word,end",
    [
        ("一小时", "21:15"),
        ("两小时", "22:15"),
        ("2 个小时", "22:15"),
        ("三小时", "23:15"),
        ("3小时", "23:15"),
        ("3h", "23:15"),
        ("往后三小时", "23:15"),
        ("一个半小时", "21:45"),
        ("1.5小时", "21:45"),
        ("半小时", "20:45"),
        ("90分钟", "21:45"),
        ("1小时30分钟", "21:45"),
    ],
)
def test_both_tools_receive_explicit_end(word, end):
    plan = make_plan(f"查询 {STAMP} 起{word}全域实况落雷，并统计 FDR-03走廊落雷。", {})
    assert [a["line_id"] for _, a in plan.steps] == [None, "FDR-03"]
    for tool, args in plan.steps:
        assert tool == "query_lightning"
        assert args["start_time"] == STAMP
        assert args["end_time"] == f"2026-06-23T{end}:00+08:00"


@pytest.mark.parametrize("window", ["起三小时", "起3个小时", "至次日01:15", "至2026-06-24 01:15"])
def test_midnight(window, bundle):  # noqa: F811
    with TestClient(app) as client:
        result = client.post(
            "/api/chat", json={"message": f"查询 2026-06-23 22:15 {window}全域实况落雷"}
        ).json()
    assert result["outcome"] == "answered"
    assert result["context"]["end_time"] == "2026-06-24T01:15:00+08:00"
    assert len(result["trace"][0]["result"]["data"]["frames"]) == 12


@pytest.mark.parametrize(
    "word",
    [
        "起0小时",
        "起-1小时",
        "起31天",
        "起二到三小时",
        "起2小时或3小时",
        "至 21:15 共三小时",
        "起几小时",
        "起超过两天",
    ],
)
def test_never_silently_substitute_one_hour(word):
    plan = make_plan(f"{STAMP} {word} 全域实况落雷", {})
    assert plan.prompt and not plan.steps


def test_context_and_raw_boundaries(bundle):  # noqa: F811
    with TestClient(app) as client:

        def ask(message, prev=None):
            return client.post(
                "/api/chat", json=dict(message=message, context=prev["context"] if prev else {})
            ).json()

        pending = ask("查询起三小时全域实况落雷，并统计走廊落雷")
        assert pending["outcome"] == "clarify"
        line = ask("FDR-91", pending)
        r = ask("2026-06-15 11:15", line)
        for msg, hours, total in [(None, 3, 2), ("改成两小时", 2, 1), ("那一小时呢？", 1, 0)]:
            if msg:
                r = ask(msg, r)
            assert r["outcome"] == "answered"
            assert [s["args"]["line_id"] for s in r["trace"]] == [None, "FDR-91"]
            for step in r["trace"]:
                d = step["result"]["data"]
                assert len(d["frames"]) == 4 * hours
                assert d["total_strokes"] == total == sum(f["count"] for f in d["frames"])
                assert d["end_time"] == r["effective_scope"]["end_time"]
        moved = ask("往后推1小时", r)
        assert len(moved["trace"]) == 2
        assert moved["trace"][0]["result"]["data"]["total_strokes"] == 1
        over = ask("2026-06-30 22:15 起三小时全域落雷", r)
        assert over["outcome"] == "error" and "越界" in over["answer"]


def test_joint_and_report_do_not_mix_observation_and_forecast(bundle):  # noqa: F811
    with TestClient(app) as c:
        q = "结合起报前2小时实况，研判 FDR-91 线路在 2026-06-15 12:45 起的短临预测未来3小时雷电风险。"
        joint = c.post("/api/chat", json={"message": q}).json()
        assert joint["outcome"] == "answered"
        obs = joint["trace"][0]["result"]["data"]
        assert obs["start_time"].endswith("10:45:00+08:00") and len(obs["frames"]) == 8
        assert obs["end_time"] == joint["context"]["valid_start"]
        assert joint["context"]["valid_end"].endswith("15:45:00+08:00")
        assert obs["max_current_ka"] == 1
        actual = c.post("/api/chat", json=dict(message="只看实况", context=joint["context"])).json()
        assert actual["trace"][0]["result"]["data"] == obs
        report = c.post(
            "/api/chat", json=dict(message="生成预警报告", context=joint["context"])
        ).json()
        assert report["outcome"] == "answered"
        row = report["trace"][-1]["result"]
        assert row["query"]["lookback_minutes"] == 120
        request = dict(row["query"], is_mock=False, report_id=row["data"]["report_id"])
        response = c.post("/api/report/docx", json=request)
        assert response.status_code == 200
        with ZipFile(BytesIO(response.content)) as z:
            xml = z.read("word/document.xml").decode()
            assert "前2小时落雷" in xml and "前一小时" not in xml and "10:45" in xml
        request["lookback_minutes"] = 60
        assert c.post("/api/report/docx", json=request).status_code == 409


def test_anchored_backward_and_joint_lookback(bundle):  # noqa: F811
    plan = make_plan(f"{STAMP} 往前查三小时全域落雷", {})
    assert plan.steps[0][1]["start_time"].endswith("17:15:00+08:00")
    assert plan.steps[0][1]["end_time"].endswith("20:15:00+08:00")
    plan = make_plan(
        f"结合起报前三小时实况落雷与格点概率，研判 FDR-91 线路在 {STAMP} 起三小时雷电风险", {}
    )
    assert plan.context["intent"] == "joint"
    assert plan.context["valid_end"].endswith("23:15:00+08:00")
    assert plan.steps[0][1]["start_time"].endswith("17:15:00+08:00")
    assert plan.steps[0][1]["end_time"] == plan.context["valid_start"]

    conflict = make_plan(f"{STAMP} 起3小时实况落雷与未来1小时风险联合研判", {})
    assert "起报前" in conflict.prompt and not conflict.steps


@pytest.mark.parametrize(
    "query,lines,ends",
    [
        (
            "2026年6月23日18时15分，FDR-03走廊8小时，全域3小时落雷",
            ["FDR-03", None],
            ["02:15", "21:15"],
        ),
        (
            "全域和FDR-03走廊分别查三和八小时落雷，从2026-06-23 18:15开始",
            [None, "FDR-03"],
            ["21:15", "02:15"],
        ),
        (
            "2026-06-23 18:15全域3小时，FDR-03走廊从19:15开始查八小时",
            [None, "FDR-03"],
            ["21:15", "03:15"],
        ),
        (
            "查2026-06-23 18:15-21:15全域，FDR-03 18:15-次日02:15 的走廊实况",
            [None, "FDR-03"],
            ["21:15", "02:15"],
        ),
        (
            "2026-06-23 18:15全域三小时，FDR-01和FDR-03的走廊八小时",
            [None, "FDR-01", "FDR-03"],
            ["21:15", "02:15", "02:15"],
        ),
        ("查全域2026-06-23 18:15到21:15，FDR-03八小时", [None, "FDR-03"], ["21:15", "02:15"]),
        ("对比2026-06-23 18:15起三小时和八小时全域实况落雷", [None, None], ["21:15", "02:15"]),
        (
            "查2026-06-23 18:15起90分钟全域实况和FDR-03过去两小时落雷",
            [None, "FDR-03"],
            ["19:45", "18:15"],
        ),
    ],
)
def test_natural_scope_binding(query, lines, ends):
    p = make_plan(query, {})
    assert not p.prompt
    assert [a["line_id"] for _, a in p.steps] == lines
    assert [a["end_time"][11:16] for _, a in p.steps] == ends


@pytest.mark.parametrize(
    "query",
    [
        "全域三小时，FDR-03走廊超过25小时",
        "全域三小时或FDR-03走廊八小时",
        "到21:15共8小时全域，并查FDR-03走廊2小时",
        "全域、FDR-01、FDR-03分别统计3小时和8小时",
    ],
)
def test_unclear_batch_is_not_silently_executed(query):
    plan = make_plan("2026-06-23 18:15 " + query + "落雷", {})
    assert plan.prompt and not plan.steps


MIXED_DAY = "查询 2026-06-23 18:15 起3小时全域实况落雷，并统计2026-06-23 FDR-05 走廊落雷。"


@pytest.mark.parametrize(
    "answers,start,end",
    [
        (["全天"], "23T00:00", "24T00:00"),
        (["统计这一天"], "23T00:00", "24T00:00"),
        (["选第一项"], "23T00:00", "24T00:00"),
        (["和全域一样"], "23T18:15", "23T21:15"),
        (["2"], "23T18:15", "23T21:15"),
        (["8:00至12:00"], "23T08:00", "23T12:00"),
        (["晚上6点到晚上10点"], "23T18:00", "23T22:00"),
        (["06:00", "到第三天早上八点"], "23T06:00", "25T08:00"),
        (["06:00", "24小时"], "23T06:00", "24T06:00"),
        (["22:15至次日01:15"], "23T22:15", "24T01:15"),
        (["晚上6点", "到22:00"], "23T18:00", "23T22:00"),
        (["18:00", "三小时"], "23T18:00", "23T21:00"),
        (["三小时", "下午6点"], "23T18:00", "23T21:00"),
    ],
)
def test_calendar_clarification_keeps_other_window(answers, start, end):
    p = make_plan(MIXED_DAY, {})
    for answer in answers:
        assert not p.steps and "FDR-05" in p.prompt and "18:15" in p.prompt
        p = make_plan(answer, p.context)
    area, line = [a for _, a in p.steps]
    assert (
        area["line_id"] is None
        and area["start_time"][8:16] == "23T18:15"
        and area["end_time"][8:16] == "23T21:15"
    )
    assert (
        line["line_id"] == "FDR-05"
        and line["start_time"][8:16] == start
        and line["end_time"][8:16] == end
    )


@pytest.mark.parametrize(
    "query",
    [
        MIXED_DAY.replace("FDR-05", "全天 FDR-05"),
        "2026年6月23日18点15分起全域三小时落雷和FDR-05全天落雷",
        "2026-06-23 18:15 全域三小时，FDR-05 当天落雷",
        "查询2026-06-23 这一天 FDR-05走廊落雷",
        "统计2026年6月23日 FDR-05 走廊全天落雷",
    ],
)
def test_day_queries_are_calendar_days(query):
    plan = make_plan(query, {})
    assert not plan.prompt
    a = plan.steps[-1][1]
    assert a["start_time"] == "2026-06-23T00:00:00+08:00"
    assert a["end_time"] == "2026-06-24T00:00:00+08:00"


def test_partial_date_completes_existing_duration():
    p = make_plan("查全域3小时落雷", {})
    p = make_plan("2026-06-23", p.context)
    assert not p.steps and "3小时" in p.prompt
    p = make_plan("18:15", p.context)
    assert p.steps[0][1]["end_time"] == "2026-06-23T21:15:00+08:00"


@pytest.mark.parametrize(
    "query",
    [
        "查询2026-06-23 FDR-05走廊落雷",
        "查2026-06-23 18:15全域落雷，2026-06-23 FDR-03全天落雷",
        "查2026-06-23 18:15全域落雷，FDR-03从19:15开始查3小时",
        "查2026-06-23 18:15全域3小时落雷，FDR-03从19:15开始",
        "统计2026-06-23 18:15全域及FDR-03走廊实况",
    ],
)
def test_ambiguous_windows_require_confirmation(query):
    plan = make_plan(query, {})
    assert not plan.steps and plan.prompt_reason in ("duration", "calendar_scope")


def test_explicit_and_incomplete_windows_stay_independent():
    p = make_plan("查2026-06-23 18:15全域3小时落雷，FDR-03从19:15开始", {})
    assert not p.steps
    q = make_plan("2小时", p.context)
    assert [step[1]["end_time"][11:16] for step in q.steps] == ["21:15", "21:15"]
    assert [step[1]["start_time"][11:16] for step in q.steps] == ["18:15", "19:15"]


@pytest.mark.parametrize("answer", ["6小时", "从早上六点开始"])
def test_cutoff_without_start_requires_confirmation(answer):
    p = make_plan("统计截至2026年6月15日中午12点FDR-05走廊落雷", {})
    assert not p.steps and p.prompt_reason == "cutoff"
    q = make_plan(answer, p.context)
    assert len(q.steps) == 1
    assert q.steps[0][1]["start_time"][11:16] == "06:00"
    assert q.steps[0][1]["end_time"][11:16] == "12:00"


def test_requested_result_limit_is_not_replaced_by_tool_defaults():
    p = make_plan("统计2026年6月15日早上6点起8小时全域落雷的前3个热点格点", {})
    assert p.steps[0][1]["top_n"] == 3
    risk = make_plan("查询2026-06-15 12:45 未来3小时线路风险排行前两名", {})
    assert risk.steps[0][1]["top_n"] == 2
    assert not make_plan("查询2026-06-15 12:45 未来3小时线路风险排行前30名", {}).steps


def test_before_clock_is_a_cutoff_not_a_start():
    plan = make_plan("查询 FDR-05 2026-06-15 06:00之前的落雷", {})
    assert plan.prompt_reason == "cutoff" and not plan.steps
    done = make_plan("2小时", plan.context)
    assert done.steps[0][1]["start_time"][11:16] == "04:00"
    assert done.steps[0][1]["end_time"][11:16] == "06:00"


@pytest.mark.parametrize(
    "phrase,stop",
    [
        ("起25小时", "02T01:00"),
        ("起两天", "03T00:00"),
        ("起一周", "08T00:00"),
        ("到第二天早上6点", "02T06:00"),
        ("至第三天上午六点半", "03T06:30"),
        ("到6月4日18点", "04T18:00"),
        ("到当天早上6点", "01T06:00"),
    ],
)
def test_explicit_multi_day_ranges(phrase, stop):
    p = make_plan(f"查2026-06-01 00:00 {phrase}全域实况落雷", {})
    assert p.steps and not p.prompt
    assert p.steps[0][1]["end_time"].replace(" ", "T")[8:16] == stop


def test_reverse_interval_and_multiple_durations():
    p = make_plan("截至2026-06-03 06:00 FDR-05走廊落雷", {})
    assert not p.steps
    p = make_plan("从前一天早上6点开始", p.context)
    assert p.steps[0][1]["start_time"] == "2026-06-02 06:00"
    q = make_plan("统计2026-06-01 00:00起全域三小时，FDR-05走廊两天落雷", {})
    assert [step[1]["end_time"][8:16] for step in q.steps] == ["01T03:00", "03T00:00"]


def test_long_lookback_report_and_joint(bundle):  # noqa: F811
    with TestClient(app) as c:
        q = "结合起报前两天实况，研判 FDR-91 线路在 2026-06-15 12:45 起的短临预测未来3小时雷电风险。"
        joint = c.post("/api/chat", json={"message": q}).json()
        assert joint["outcome"] == "answered"
        data = joint["trace"][0]["result"]["data"]
        assert len(data["frames"]) == 192 and data["start_time"] == "2026-06-13T12:45:00+08:00"
        report = c.post(
            "/api/chat", json=dict(message="生成预警报告", context=joint["context"])
        ).json()
        assert report["outcome"] == "answered"
        row = report["trace"][-1]["result"]
        assert row["query"]["lookback_minutes"] == 2880
        request = dict(row["query"], is_mock=False, report_id=row["data"]["report_id"])
        assert c.post("/api/report/docx", json=request).status_code == 200


@pytest.mark.parametrize(
    "phrase",
    ["我想统计到第二天的早上6点", "截止日期为2026年6月2日6点", "到六月二日早上六点", "到6月2日6时"],
)
def test_endpoint_paraphrases_preserve_the_start(phrase):
    p = make_plan("统计2026-06-01 00:00 FDR-05走廊落雷", {})
    reply = make_plan(phrase, p.context)
    assert reply.steps[0][1] == dict(
        start_time="2026-06-01 00:00", end_time="2026-06-02 06:00", line_id="FDR-05"
    )


@pytest.mark.parametrize(
    "reply",
    [
        "到6月5号24:00",
        "2026-06-05 24:00",
        "到6月5日24时",
        "到六月五号二十四点",
        "到６月５号２４：００",
        "到6月5号晚上十二点整",
        "到6月5日结束",
        "到第5天24点",
        "截至2026/6/5 24:00",
        "到2026-6-5 24:00",
        "到6月5号 24 : 00 为止",
        "到6月5号24:00:00",
        "6月5日晚上12:00",
        "到6月5号24点钟",
    ],
)
def test_midnight_end_in_followup(reply):
    first = make_plan("统计 FDR-05 走廊落雷。", {})
    pending = make_plan("2026-06-01 00:00", first.context)
    p = make_plan(reply, pending.context)
    assert len(p.steps) == 1 and not p.prompt
    args = p.steps[0][1]
    assert args["line_id"] == "FDR-05" and args["start_time"] == "2026-06-01 00:00"
    assert parse_time(args["end_time"]) == parse_time("2026-06-06 00:00")


@pytest.mark.parametrize(
    "text",
    [
        "2026年6月1日零点至6月5日24时的全域落雷",
        "统计2026年6月1日00:00到6月5日24:00全域落雷",
        "2026-06-01 00:00到2026-06-05 24:00全域落雷",
        "统计截至2026-06-05 24:00 过去五天全域落雷",
        "查询2026-06-01 00:00 至 6月5号晚上十二点全域落雷",
    ],
)
def test_direct_midnight_ranges(text):
    p = make_plan(text, {})
    args = p.steps[0][1]
    assert parse_time(args["start_time"]) == parse_time("2026-06-01 00:00")
    assert parse_time(args["end_time"]) == parse_time("2026-06-06 00:00")


def test_midnight_is_not_noon_or_duration():
    p = make_plan("统计2026-06-01 08:00起全域落雷", {})
    for reply, expected in [
        ("到6月5号中午12点", "05 12:00"),
        ("到6月5号凌晨十二点", "05 00:00"),
        ("到24:00", "02 00:00"),
        ("到次日24点", "03 00:00"),
        ("24小时", "02 08:00"),
    ]:
        args = make_plan(reply, p.context).steps[0][1]
        assert parse_time(args["end_time"]) == parse_time("2026-06-" + expected)
    assert parse_time("2026-06-05T24:00:00.000Z") == parse_time("2026-06-06 08:00")
    assert parse_time("2026-12-31T24:00+08:00") == parse_time("2027-01-01 00:00")
    for bad in [
        "2026-06-05 24:00:00.0000001",
        "2026-06-05 24:30",
        "2026-06-05 24:00:01",
        "2026-06-31 24:00",
        "9999-12-31 24:00",
    ]:
        with pytest.raises(ToolInputError):
            parse_time(bad)


def test_multiple_midnight_ranges_keep_separate_dates():
    plan = make_plan(
        "查2026-06-01 00:00至6月5号24:00全域，FDR-05 2026-06-02 08:00至24:00走廊落雷", {}
    )
    assert [a["end_time"][:16] for _, a in plan.steps] == ["2026-06-06T00:00", "2026-06-03T00:00"]
    p = make_plan(MIXED_DAY, {})
    p = make_plan("08:00", p.context)
    p = make_plan("到当日24点", p.context)
    assert [args["end_time"][8:16] for _, args in p.steps] == ["23T21:15", "24T00:00"]


@pytest.mark.parametrize(
    "date_range,reply,start,end",
    [
        ("2026年6月1号到6月5号早上8点", "从早上6点开始", "01T06:00", "05T08:00"),
        ("2026-06-01 至 2026-06-05 08:00", "第一项", "01T00:00", "05T08:00"),
        ("2026-06-01至6月5号24:00", "从零点开始", "01T00:00", "06T00:00"),
        ("2026-06-01 00:00至6月5号", "早上8点", "01T00:00", "05T08:00"),
        ("2026-06-01 00:00至2026-06-05", "24:00", "01T00:00", "06T00:00"),
    ],
)
def test_missing_clock_on_only_one_side_of_range(date_range, reply, start, end):
    query = f"查询 2026-06-23 18:15 起3小时全域实况落雷，并统计{date_range} FDR-05 走廊落雷。"
    p = make_plan(query, {})
    for text in ("哪个时间不充分", "查历史落雷", reply):
        assert p.prompt_reason == "calendar_scope" and not p.steps
        assert "FDR-05" in p.prompt and "18:15" in p.prompt
        p = make_plan(text, p.context)
    area, line = [a for _, a in p.steps]
    assert (area["start_time"][8:16], area["end_time"][8:16]) == ("23T18:15", "23T21:15")
    assert (line["start_time"][8:16], line["end_time"][8:16]) == (start, end)


@pytest.mark.parametrize(
    "phrase",
    [
        "起始时间是2026-06-01 00:00",
        "6月1号从零点开始",
        "零点吧",
        "FDR-05 走廊的开始时间是6月1号零点",
        "从00:00到6月5号早上八点",
    ],
)
def test_start_reply_in_natural_sentence(phrase):
    p = make_plan(
        "查询2026-06-23 18:15起3小时全域实况落雷，并统计6月1号到6月5号早上8点 FDR-05 走廊落雷。", {}
    )
    for msg in ("哪个时间不充分", "查历史落雷", "到6月5号早上8点", "是零点还是八点？", phrase):
        assert not p.steps and "FDR-05" in p.prompt
        p = make_plan(msg, p.context)
    assert p.steps[1][1]["start_time"] == "2026-06-01T00:00:00+08:00"
    assert p.steps[1][1]["end_time"] == "2026-06-05T08:00:00+08:00"


def test_explain_single_missing_endpoint_keeps_anchor():
    p = make_plan("统计2026-06-01 00:00 FDR-05走廊落雷", {})
    q = make_plan("哪个时间不充分", p.context)
    assert q.prompt_reason == "duration" and "截止" in q.prompt and q.context == p.context
    r = make_plan("到6月5号24:00", q.context)
    assert r.steps[0][1]["end_time"] == "2026-06-06 00:00"


BASE_CUTOFF = (
    "查询 2026-06-23 18:15 起3小时全域实况落雷，并统计 2026年6月1号到2026年6月5号FDR-01 走廊落雷。"
)


@pytest.mark.parametrize(
    "messages",
    [
        ["可不可以将上面的统计改成FDR-01 走廊落雷到6月5号早上8点"],
        ["FDR-01 走廊落雷到6月5号早上8点"],
        ["把FDR-01的截止时间改成2026-06-05 08:00。"],
        ["全域不变，FDR-01改到6月5日早上八点"],
        ["帮我把走廊的截止时间改为六月五号上午八点"],
        ["把截止时间改到6月5号早上8点", "FDR-01"],
        ["改到6月5日08:00", "第2项"],
        ["FDR-01 统计到6月5号", "早上8点"],
        ["FDR-01截止到早上八点", "6月5号"],
        ["把FDR-01截止时间改一下", "到6月5号早上8点"],
        ["可否将 fdr-01 调整到 6月5号 8:00"],
    ],
)
def test_change_only_named_boundary(messages):
    base = make_plan(BASE_CUTOFF, {})
    p = base
    for i, msg in enumerate(messages):
        if i:
            assert not p.steps and p.prompt
        p = make_plan(msg, p.context)
    assert p.steps[0] == base.steps[0]
    assert p.steps[1][1] == dict(
        line_id="FDR-01",
        start_time="2026-06-01T00:00:00+08:00",
        end_time="2026-06-05T08:00:00+08:00",
    )
    assert base.context["observation_windows"][1]["end_time"].startswith("2026-06-06")


@pytest.mark.parametrize(
    "msg",
    [
        "FDR-01截止到6月1号00:00",
        "FDR-01改到5月31日23:59",
        "改到6月5号早上8点",
        "把FDR-99查到6月5号早上8点",
        "FDR-01 统计到 6月5日24:01",
        "FDR-01截止到6月31号早上八点",
        "FDR-01截止到6月5号08:00还是09:00",
    ],
)
def test_no_execution_when_correction_is_ambiguous_or_invalid(msg):
    p = make_plan(msg, make_plan(BASE_CUTOFF, {}).context)
    assert not p.steps and p.prompt


def test_revise_shared_and_backward_intervals():
    both = make_plan("查询2026-06-01 00:00起五天全域和FDR-01走廊落雷", {})
    p = make_plan("将FDR-01走廊统计到6月5号早上8点", both.context)
    assert [args["end_time"][:16] for _, args in p.steps] == [
        "2026-06-06T00:00",
        "2026-06-05T08:00",
    ]
    back = make_plan("查2026-06-06 00:00全域过去3小时，FDR-01走廊过去五天落雷", {})
    q = make_plan("只查FDR-01到6月5日8点", back.context)
    assert len(q.steps) == 1
    assert q.steps[0][1]["start_time"] == "2026-06-01T00:00:00+08:00"
    assert q.steps[0][1]["end_time"] == "2026-06-05T08:00:00+08:00"
