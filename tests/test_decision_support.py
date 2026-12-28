"""Regression coverage for local decision evidence, cutoffs and public documents."""

import re
from copy import deepcopy
from io import BytesIO
from xml.etree import ElementTree
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from test_june_hindcasts import publication  # noqa: F401

from agent import decision
from agent.evidence import valid_result
from agent.report_docx import render_docx
from agent.warning_report import chat_text, make_report
from realtime.replay_gateway import Question, app, respond
from scripts.agent_tools import TOOL_SCHEMAS, execute_tool

pytestmark = pytest.mark.usefixtures("publication")
STAMP = "2026-06-15 12:45"
PRODUCT = dict(product="1h_3h", head=2)


def query(line, **opts):
    out = execute_tool("search_measures", dict(line_id=line, **opts))
    assert out["ok"], out
    return out["data"]


def test_no_future_records_or_grid_data():
    early = query("FDR-01", as_of="2026-06-01 00:00")
    assert early["profile"]["corridor"]["total"] == 0
    on_event = query("FDR-01", as_of="2026-06-13 19:53:35")
    assert [i["fault_id"] for i in on_event["profile"]["history"]] == ["FT-0005"]
    a, b = query("FDR-01"), query("FDR-02")
    assert a["items"][0]["measure_id"] == "M014"
    assert b["items"][0]["measure_id"] == "M003"
    assert a["profile"]["corridor"]["total"] == 1130
    assert query("FDR-05", as_of=STAMP)["items"][0]["measure_id"] != "M005"
    assert query("FDR-05", as_of="2026-06-18 00:00")["items"][0]["measure_id"] == "M005"
    assert query("FDR-03", as_of=STAMP)["items"][0]["measure_id"] == "M004"


def test_template_combines_selected_forecast_and_line():
    out = respond(
        Question(message="FDR-01 线路在 2026-06-15T12:45 起的短临预测未来3小时有哪些防雷措施建议？")
    )
    p = out["trace"][-1]["result"]["data"]["profile"]
    assert p["prediction"]["head"] == 2 and p["peak"]["cell_id"] == 1533
    assert "0.1690" in out["answer"] and "M014" in out["answer"]
    assert query("FDR-02", query="接地")["cards"]["K7"]["page"] == 145
    assert "K7" in respond(Question(message="查K7条款"))["answer"]


@pytest.mark.parametrize("line", ["FDR-01", "FDR-07", None])
def test_verified_inline_references(line):
    args = dict(time=STAMP, line_id=line, forecast=PRODUCT, lookback_minutes=180)
    out = execute_tool("build_report", args)
    assert out["ok"]
    d = out["data"]
    view = make_report(d, d["evidence"])
    body = chat_text(view)
    assert body.startswith("## " + (line or "全网") + " 雷电预警报告")
    assert "优先级" not in body and "priority=" not in body
    used = set(re.findall(r"\[([EKM]\d+)\]", body))
    assert {e["id"] for e in d["evidence"]} <= used <= d["citations"].keys()
    assert {"K1", "K3", "M007"} <= used
    assert "历史对照" in body and "台账计数" in body
    if line == "FDR-01":
        assert "1533" in body and "66.7%" in body and "0.0310" in body
    with ZipFile(BytesIO(render_docx(view))) as z:
        xml = ElementTree.fromstring(z.read("word/document.xml"))
        assert len(xml.findall(".//{*}vertAlign")) >= len(used)
        assert "PDF 第 10 页" in "".join(xml.itertext())
    for field in ("citations", "references"):
        broken = deepcopy(out)
        broken["data"][field] = {}
        assert not valid_result("build_report", args, broken, TOOL_SCHEMAS)


def test_pdf_allowlist_and_integrity(monkeypatch, tmp_path):
    with TestClient(app) as c:
        for code in decision.DOCUMENTS:
            r = c.get("/api/knowledge/" + code)
            assert r.status_code == 200 and r.content.startswith(b"%PDF-")
        assert c.get("/api/knowledge/index.json").status_code == 404
        monkeypatch.setattr(decision, "DIR", tmp_path)
        (tmp_path / "NEA-2023.pdf").write_bytes(b"wrong")
        assert c.get("/api/knowledge/NEA-2023").status_code == 404
        assert not decision.references(["K3"])["K3"]["pdf"]
