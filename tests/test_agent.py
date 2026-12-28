import json

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from agent.planner import RulePlanner
from scripts.agent_tools import CORE_TOOLS
from scripts.lightning_agent import build_graph, run_agent, save_results

T = "2026-06-01 08:00"
Q = f"{T} 结合前一小时实况落雷与格点概率研判 MOCK-LINE-001 风险"


def names(reply):
    return [t["tool"] for t in reply["trace"]]


def test_joint_real_graph(tmp_path, monkeypatch):
    result = run_agent(Q)
    assert names(result) == ["query_lightning", "assess_line_risk", "query_grid_probability"]
    assert result["iterations"] == 4 and result["status"] == "answered"
    assert result["ok"] and "模拟" in result["answer"]
    assert result["mode"] == "本地规则规划"
    assert len(set(t["tool_call_id"] for t in result["trace"])) == 3
    for i, row in enumerate(result["trace"], 1):
        assert row["iteration"] == i and row["elapsed_ms"] >= 0
        assert row["result"]["summary"] in result["answer"]
    monkeypatch.setattr("scripts.lightning_agent.ROOT", tmp_path)
    save_results(result)
    assert json.loads((tmp_path / "results/agent_trace.json").read_text(encoding="utf-8")) == result
    report = run_agent(T + " 生成预警报告 起报前一小时")
    assert names(report) == ["get_data_capabilities", "build_report"]
    save_results(report)
    assert (tmp_path / "results/risk_report.md").is_file()


def test_never_stopping_planner():
    class Endless:
        def chat(self, state):
            i = state["iterations"]
            if i:
                last = state["messages"][-1]
                assert isinstance(last, ToolMessage)
                assert last.tool_call_id == str(i) and json.loads(last.content)["ok"]
            return AIMessage(
                content="", tool_calls=[dict(name="get_data_capabilities", args={}, id=str(i + 1))]
            )

    result = run_agent("能力", max_iterations=3, graph=build_graph(Endless()))
    assert not result["ok"] and result["status"] == "max_iterations"
    assert "已达到最大工具调用轮次" in result["answer"]
    assert len(result["trace"]) == result["iterations"] == 3


def test_unknown_tool_cannot_execute():
    class BadPlanner(RulePlanner):
        def chat(self, state):
            if not state["iterations"]:
                return AIMessage(
                    content="", tool_calls=[dict(name="unregistered", args={}, id="x")]
                )
            return super().chat(state)

    result = run_agent("能力", graph=build_graph(BadPlanner()))
    assert "拒绝执行" in result["answer"] and not result["ok"]


def test_unexpected_failure(monkeypatch):
    def fail(**kwargs):
        raise RuntimeError("private implementation detail")

    monkeypatch.setitem(CORE_TOOLS, "query_lightning", fail)
    result = run_agent(Q)
    assert not result["ok"] and names(result) == ["query_lightning"]
    assert "执行失败" in result["answer"] and "private" not in str(result)


def test_followup_and_isolation():
    first = run_agent("MOCK-LINE-001 风险怎么样？")
    assert not first["trace"] and "起报时刻" in first["answer"]
    second = run_agent(T, context=first["context"])
    assert names(second) == ["assess_line_risk"] and "MOCK-LINE-001" in second["answer"]
    third = run_agent("那 MOCK-LINE-002 呢", context=second["context"])
    assert "MOCK-LINE-002" in third["answer"] and third["trace"][0]["args"]["time"] == T
    assert not run_agent("那 MOCK-LINE-002 呢")["trace"]


@pytest.mark.parametrize(
    "q",
    [
        "带电作业风险？",
        "能预测哪基塔会被雷击吗？",
        "跳闸概率？",
        "未来24小时适合巡检吗？",
        "未来3.5小时雷电风险",
    ],
)
def test_guardrails(q):
    result = run_agent(q)
    assert names(result) == ["get_data_capabilities"] and result["outcome"] == "refused"


@pytest.mark.parametrize(
    "q,error",
    [
        (T + " 格点 4615 概率", "格点"),
        (T + " FDR-999 风险", "未知线路"),
        ("2026-02-30 18:00 至 19:00 落雷", "时间"),
    ],
)
def test_errors_in_graph(q, error):
    result = run_agent(q)
    assert result["outcome"] == "error" and error in result["trace"][0]["result"]["error"]
    assert "Traceback" not in str(result)


def test_dual_observation_and_live():
    assert not run_agent("当前落雷")["trace"]
    live = run_agent("当前落雷", current_frame="2026-06-01T00:00:00Z")
    assert live["trace"][0]["result"]["data"]["total_strokes"] == 1
    result = run_agent("查询 2026-06-01 07:00 至 08:00 全域落雷和 MOCK-LINE-001 走廊落雷")
    assert names(result) == ["query_lightning"] * 2
    assert result["trace"][0]["args"].get("line_id") is None
    assert result["trace"][1]["args"]["line_id"] == "MOCK-LINE-001"
