"""Regression scenarios at the same boundary used by the chat UI."""

from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from test_june_hindcasts import publication  # noqa: F401

from agent import local_forecasts
from agent.data_provider import DataError
from realtime.replay_gateway import Question, ReportRequest, download_report, respond
from scripts import lightning_agent

STAMP = "2026-06-15 12:45"
ISSUE = STAMP + " 双头第2头 "
LINE = ISSUE + "FDR-05 风险如何"


@pytest.fixture(autouse=True)
def local_only(monkeypatch, publication):  # noqa: F811
    monkeypatch.setenv("LIGHTNING_AGENT_PLANNER", "rule")


def ask(message, last=None, **kwargs):
    return respond(Question(message=message, context=(last or {}).get("context", {}), **kwargs))


def result(r):
    assert r["outcome"] == "answered", r["answer"]
    return r["trace"][-1]["result"]["data"]


def test_explicit_boundaries():
    incomplete = ask("查询 11:45–12:45 全域实况落雷，检查 12:45 是否计入")
    assert not incomplete["trace"]
    row = result(ask("2026年6月15日", incomplete))
    assert [x["count"] for x in row["frames"]] == [626, 584, 630, 1261]
    assert result(ask("查询 2026-06-15 11:45 到 2026-06-15 11:45 全域落雷"))["total_strokes"] == 0
    assert not ask("查询 2026-06-15 11:45 落雷")["trace"]
    assert result(ask("查询 2026-06-15 11:45 起25小时全域落雷"))["total_strokes"] == 10926


def test_risk_followup_preserves_scope():
    initial = ask("FDR-05 在 12:45 风险如何")
    assert not initial["trace"]
    first = ask("2026年6月15日 双头第2头", initial)
    assert result(first)["risk_score"] == pytest.approx(0.2084, abs=0.00005)
    towers = ask("它的暴露杆塔呢", first)
    assert "0/295" in towers["answer"]
    changed = result(ask("再看 13:00", towers))
    assert changed["line_id"] == "FDR-05" and changed["risk_score"] == pytest.approx(
        0.2186, abs=0.00005
    )
    assert not ask("fdr-05 在 2026-06-15 12:47 双头第2头 风险如何")["trace"]


def test_rebuild_and_download_matching_top_n():
    a = ask(ISSUE + "起报前一小时 生成雷电预警报告 重点线路 top3")
    b = ask("重点线路 top3 改 top5 重新生成", a)
    assert result(a)["report_id"] != result(b)["report_id"]
    for r, n in [(a, 3), (b, 5)]:
        d = result(r)
        assert d["top_n"] == n and all("[" + e["id"] + "]" in r["answer"] for e in d["evidence"])
        req = ReportRequest(**r["trace"][-1]["args"], report_id=d["report_id"], is_mock=False)
        doc = download_report(req)
        with ZipFile(BytesIO(doc.body)) as f:
            root = ElementTree.fromstring(f.read("word/document.xml"))
        assert len(root.find(".//{*}tbl").findall("{*}tr")) == 1 + n
        assert "E1" in "".join(root.itertext())
        assert download_report(req.model_copy(update={"top_n": n + 1})).status_code == 409


def test_batch_and_timeout(monkeypatch):
    a = ask("对比 FDR-05/FDR-01 12:45 风险，查前 1 h 落雷，检索措施并生成报告")
    b = ask("2026年6月15日", a)
    c = ask("双头第2头", b)
    assert not a["trace"] and not b["trace"]
    assert result(c)["lookback_minutes"] == 60
    assert "|FDR-05|13|" in c["answer"] and "|FDR-01|3|" in c["answer"]
    original = lightning_agent.execute_tool

    def faulty(name, args):
        if name == "query_grid_probability":
            raise TimeoutError
        return original(name, args)

    monkeypatch.setattr(lightning_agent, "execute_tool", faulty)
    r = ask(ISSUE + "FDR-05 联合研判 起报前一小时")
    assert r["outcome"] == "partial" and "13 次" in r["answer"] and "0.2084" in r["answer"]
    assert r["trace"][-1]["final_answer"] == r["answer"]


@pytest.mark.parametrize("screen,word", [("disconnected", "中断"), ("ended", "结束")])
def test_discard_unavailable_frame(screen, word):
    old = ask("现在实时落雷", current_frame=STAMP)
    assert result(old)["total_strokes"] == 2319
    r = ask("当前落雷次数", old, screen=screen)
    assert word in r["answer"] and "2319" not in r["answer"]


@pytest.mark.parametrize(
    "product,head,tp,fp,fn",
    [("1h_3h", 2, 1099, 868, 4), ("1h_24", 1, 979, 793, 18), ("3h_8", 1, 1069, 710, 34)],
)
def test_same_window_verification(product, head, tp, fp, fn):
    view = dict(product=product, head=head)
    digest = local_forecasts.dashboard(STAMP, view)["meta"]["sidecar_sha256"]

    def verify(version):
        return ask(
            "当前帧预测校验 POD/FAR/CSI 是多少？",
            current_frame=STAMP,
            replay=dict(**view, sidecar_sha256=version),
        )

    d = result(verify(digest))["verification"]
    assert [d["metrics"][k] for k in ("tp", "fp", "fn")] == [tp, fp, fn]
    assert sum(d["bands"]["probability"]["counts"]) == 4615
    assert sum(d["bands"]["conditional_count"]["counts"]) == tp + fn
    with pytest.raises(DataError):
        verify("0" * 64)


def test_no_future_observation_or_invented_labels():
    assert ask("查询未来3小时实况落雷")["outcome"] == "refused"
    r = ask("查询 2026-06-30 23:45 的 1h_24 第24头预测校验 POD FAR CSI")
    assert r["outcome"] == "error" and "不可用" in r["answer"]


def test_verification_clock_then_date_and_product_change():
    a = ask("12:45 双头第2头 预测校验")
    assert not a["trace"] and a["context"]["issue_clock"] == "12:45"
    b = ask("2026年6月15日", a)
    assert b["trace"][0]["child_agent"] == "预测校验"
    assert result(b)["verification"]["metrics"]["tp"] == 1099
    c = ask("再看 13:00", b)
    assert result(c)["verification"]["meta"]["frame_time"].startswith("2026-06-15T13:00")
    d = ask("切到 3h×8 再看", c)
    assert not d["trace"] and not d["context"].get("head")
    e = ask("第1头", d)
    assert result(e)["verification"]["meta"]["product"] == "3h_8"
    realtime = ask("当前落雷次数", current_frame=STAMP)
    assert realtime["trace"][0]["child_agent"] == "实时回放"
    assert result(realtime)["total_strokes"] == 2319
