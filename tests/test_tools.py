"""Issue #4: verify the public contract and fail closed on unsupported inputs."""

import json
from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator

from agent.data_provider import ROOT, SAMPLE, SCHEMA, TOWERS, DataError, FrameProvider, provider
from scripts.agent_tools import CORE_TOOLS, TOOL_SCHEMAS, execute_tool, risk_level

T = "2026-06-01 08:00"
LINE = "MOCK-LINE-001"


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(tmp_path))
    (tmp_path / "measures_library.csv").write_text(
        "measure_id,category,measure_text,applicable_voltage,source_type,citation,priority\n"
        "DEMO1,接地,合成测试文本,10kV,规程,TEST-001,1\n"
        "DEMO2,绝缘,过滤电压,35kV,规程,TEST-002,1\n",
        encoding="utf-8-sig",
    )
    (tmp_path / "regulations_index.csv").write_text(
        "reg_id,title,code\nDEMOREG,测试标准,TEST-001\n", encoding="utf-8-sig"
    )


def test_seven_contracts(library):
    valid = {
        "query_lightning": {"start_time": T, "end_time": "2026-06-01 09:00"},
        "query_grid_probability": {"time": T},
        "assess_line_risk": {"time": T, "line_id": LINE},
        "rank_risk_lines": {"time": T},
        "search_measures": {"query": "接地"},
        "get_data_capabilities": {},
        "build_report": {"time": T, "lookback_minutes": 60},
    }
    assert valid.keys() == TOOL_SCHEMAS.keys() == CORE_TOOLS.keys()
    for name, args in valid.items():
        schema = TOOL_SCHEMAS[name]
        for part in ("input", "output"):
            Draft202012Validator.check_schema(schema[part])
        Draft202012Validator(schema["input"]).validate(args)
        result = execute_tool(name, args)
        assert set(result) == {"ok", "tool", "data", "query", "summary", "sources", "caveats"}
        assert result["ok"] and result["summary"] and result["sources"] and result["caveats"]
        assert result["tool"] == name
        assert json.loads(json.dumps(result, allow_nan=False)) == result
        Draft202012Validator(schema["output"]).validate(result["data"])


def test_grid_time_and_range():
    value = execute_tool(
        "query_grid_probability", {"time": "2026-06-01T00:14:59Z", "cell_id": 2307}
    )
    data = value["data"]
    assert data["requested_time"] == "2026-06-01T00:14:59Z"
    assert data["frame_time"] == "2026-06-01T08:00:00+08:00"
    assert data["prob_mean"] == data["prob_max"] == 0.18
    args = dict(time=T, cell_id=2307)
    assert (
        execute_tool("query_grid_probability", dict(args, threshold=0.18))["data"][
            "cells_ge_threshold"
        ]
        == 1
    )
    assert (
        execute_tool("query_grid_probability", dict(args, threshold=0.19))["data"][
            "cells_ge_threshold"
        ]
        == 0
    )
    assert execute_tool("query_grid_probability", {"time": T, "cell_id": 0})["ok"]


def test_event_boundaries_and_zero_frames():
    def run(a, b, line=None):
        return execute_tool(
            "query_lightning",
            {"start_time": "2026-06-01 " + a, "end_time": "2026-06-01 " + b, "line_id": line},
        )["data"]

    assert run("08:00", "08:04")["total_strokes"] == 0
    assert run("08:04", "08:19")["total_strokes"] == 1
    assert run("08:00", "09:00", LINE)["total_strokes"] == 4
    zero = run("08:00", "09:00", "MOCK-LINE-003")
    assert [r["count"] for r in zero["frames"]] == [0] * 4
    assert zero["max_current_ka"] is None and zero["negative"] is None
    args = {"start_time": "2026-06-01 00:00", "end_time": "2026-06-02 00:00"}
    assert len(execute_tool("query_lightning", args)["data"]["frames"]) == 96


def test_risk_aggregation_counts_each_tower():
    a = execute_tool("assess_line_risk", dict(time=T, line_id=LINE))["data"]
    grid = provider().frame(32)["probability_grid"]
    assert a["tower_prob_mean"] == pytest.approx((2 * grid[32][35] + grid[32][36]) / 3)
    assert a["risk_score"] == a["tower_prob_mean"]
    b = execute_tool("rank_risk_lines", dict(time=T, top_n=1))["data"]
    assert len(b["rank"]) == 1 and sum(b["level_distribution"].values()) == 3
    assert [risk_level(x) for x in (0.19, 0.2, 0.35, 0.5, 1.2)] == list("蓝黄橙红红")


def test_measures_and_evidence(library):
    items = execute_tool("search_measures", {})["data"]["items"]
    assert len(items) == 1 and items[0]["reg_ids"] == ["DEMOREG"]
    report = execute_tool("build_report", dict(time=T, lookback_minutes=60))["data"]
    assert report["markdown"].count("## ") == 5
    assert "DEMO1" in report["markdown"] and "TEST-001" in report["markdown"]
    for record in report["evidence"]:
        assert record["sources"] and f"[{record['id']}]" in report["markdown"]


def test_missing_measures(tmp_path, monkeypatch):
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(tmp_path))
    assert "不可用" in execute_tool("search_measures", {})["error"]
    assert "本地措施检索" not in execute_tool("get_data_capabilities", {})["data"]["supported"]
    assert (
        "不可用"
        in execute_tool("build_report", dict(time=T, lookback_minutes=60))["data"]["markdown"]
    )


@pytest.mark.parametrize(
    "name,args,reason",
    [
        ("assess_line_risk", dict(time=T, line_id="FDR-99"), "线路"),
        ("query_grid_probability", dict(time="2026-06-31 12:00"), "时间"),
        ("query_grid_probability", dict(time="2026-06-02 00:00"), "越界"),
        ("query_grid_probability", dict(time=T, cell_id=-1), "格点"),
        ("query_grid_probability", dict(time=T, cell_id=4615), "格点"),
        ("query_grid_probability", dict(time=T, cell_id=True), "格点"),
        ("query_grid_probability", dict(time=T, head=2), "参数"),
        ("query_lightning", dict(start_time=T, end_time="2026-06-02 08:01"), "越界"),
        ("query_lightning", dict(start_time=T, end_time=T), "结束时间"),
        ("rank_risk_lines", dict(time=T, top_n=0), "整数"),
        ("build_report", dict(time="2026-06-01 00:00", lookback_minutes=60), "不足"),
        ("unknown", {}, "未注册"),
    ],
)
def test_invalid(name, args, reason):
    result = execute_tool(name, args)
    assert set(result) == {"ok", "tool", "error"}
    assert not result["ok"] and reason in result["error"] and "Traceback" not in str(result)


def test_source_guardrails(tmp_path):
    with pytest.raises(DataError):
        FrameProvider(tmp_path)
    for filename in (TOWERS, SCHEMA, SAMPLE):
        path = tmp_path / filename
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes((ROOT / filename).read_bytes())
    sample = json.loads((ROOT / SAMPLE).read_text())
    for change in (
        {"is_mock": False},
        {"frame_time": "2025-06-01T00:00:00Z"},
        {"probability_grid": []},
        {"lightning_points": [dict(sample["lightning_points"][0], cell_id=0)]},
    ):
        (tmp_path / SAMPLE).write_text(json.dumps(dict(deepcopy(sample), **change)))
        with pytest.raises(DataError):
            FrameProvider(tmp_path)


def test_report_uses_exact_priority_and_verifiable_regulations(library, tmp_path):
    with (tmp_path / "measures_library.csv").open("a", encoding="utf-8") as handle:
        handle.write(
            "DEMO3,分类,第二项,10kV/35kV,规程,《测试标准》,2\n"
            "DEMO4,分类,第三项,10kV,汇总,TEST-0012,3\n"
            "DEMO0,分类,不适用,110kV,规程,TEST-001,2\n"
        )
    report = execute_tool("build_report", dict(time=T, lookback_minutes=60))["data"]
    evidence = report["evidence"][-3:]
    assert [item["query"]["risk_level"] for item in evidence] == list("红橙黄")
    assert all(item["query"]["query"] is None for item in evidence)
    rows = [item["data"]["items"][0] for item in evidence]
    assert [row["measure_id"] for row in rows] == ["DEMO1", "DEMO3", "DEMO4"]
    assert [row["reg_ids"] for row in rows] == [["DEMOREG"], ["DEMOREG"], []]
    assert [row["priority"] for row in rows] == [1, 2, 3]
    text = report["markdown"]
    assert all(f"priority={n}" in text for n in (1, 2, 3))
    assert "reg_ids=DEMOREG" in text and "无明确索引匹配" in text
    assert "不适用" not in text and "演示关键词" not in text


@pytest.mark.parametrize("value", ["0", "4", "1.5", "x"])
def test_invalid_library_priority_is_not_available(library, tmp_path, value):
    with (tmp_path / "measures_library.csv").open("a", encoding="utf-8") as handle:
        handle.write(f"TEST,分类,样例,10kV,规程,TEST-001,{value}\n")
    assert "优先级" in execute_tool("search_measures", {})["error"]
    caps = execute_tool("get_data_capabilities", {})["data"]
    assert "search_measures" not in caps["available_tools"]
    assert (
        "措施库不可用" in execute_tool("build_report", dict(time=T, lookback_minutes=60))["summary"]
    )


@pytest.mark.parametrize(
    "key,value",
    [("reg_ids", ["OTHER"]), ("priority", True), ("priority", 2), ("applicable_voltage", "110kV")],
)
def test_tampering_with_measure_metadata_stops_report(library, monkeypatch, key, value):
    original = CORE_TOOLS["build_report"]

    def corrupt(**kwargs):
        result = original(**kwargs)
        result["data"]["evidence"][3]["data"]["items"][0][key] = value
        return result

    monkeypatch.setitem(CORE_TOOLS, "build_report", corrupt)
    assert not execute_tool("build_report", dict(time=T, lookback_minutes=60))["ok"]


def test_time_bounds_are_required_by_tool_contract():
    for tool, args, required in [
        ("query_lightning", {"start_time": T}, "end_time"),
        ("build_report", {"time": T}, "lookback_minutes"),
    ]:
        assert required in TOOL_SCHEMAS[tool]["input"]["required"]
        assert not execute_tool(tool, args)["ok"]
