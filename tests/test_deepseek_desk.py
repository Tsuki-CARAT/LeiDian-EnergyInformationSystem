"""Offline checks of the DeepSeek wire boundary, using the small synthetic local bundle."""

import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage
from test_local_forecasts import bundle as local_bundle  # noqa: F401

from agent.deepseek_planner import SLOT_TOOLS, DeepSeekPlanner
from agent.openai_planner import PlannerError
from realtime.replay_gateway import app
from scripts.lightning_agent import run_agent


@pytest.fixture
def wire(monkeypatch, local_bundle):  # noqa: F811
    return install_offline_model(monkeypatch)


def install_offline_model(monkeypatch):
    monkeypatch.setenv("LIGHTNING_AGENT_PLANNER", "deepseek")
    seen = []

    class Model:
        def invoke(self, messages):
            seen.append(messages)
            last = messages[-1].content
            if last.startswith("结束"):
                refs = [m.content.split()[0] for m in messages if isinstance(m, ToolMessage)]
                return AIMessage(content=" ".join(refs))
            goal = json.loads(last)
            action = {
                "统计时段内的实况落雷": "query_lightning",
                "研判指定线路的风险": "assess_line_risk",
                "查询格点概率": "query_grid_probability",
                "按风险对线路排名": "rank_risk_lines",
                "核对可用数据及能力": "get_data_capabilities",
                "生成带证据的预警报告": "build_report",
                "查找有出处的防雷措施": "search_measures",
            }[goal["目标"]]
            return AIMessage(
                content="",
                tool_calls=[dict(name=action, id=f"call_{len(seen)}", args={"slot": goal["slot"]})],
            )

    monkeypatch.setattr(DeepSeekPlanner, "bind", lambda self: Model())
    return seen


def test_joint_local_chat(wire):
    with TestClient(app) as client:
        assert client.get("/api/tools").json()["planner"] == "deepseek"

        def ask(message, context=None):
            return client.post(
                "/api/chat", json={"message": message, "context": context or {}}
            ).json()

        first = ask("FDR-91 风险怎么样？")
        assert first["outcome"] == "clarify" and not wire
        second = ask("2026-06-15 12:45 双头第2头", first["context"])
        assert "0.6000" in second["answer"]
        joint = ask("FDR-91 2026-06-15 12:45 双头第2头 联合研判 起报前一小时 私有词")
        assert joint["outcome"] == "answered" and not joint["is_mock"]
        assert joint["model_responses"] == 4 and joint["rendering"] == "verified_refs"
        assert [s["tool"] for s in joint["trace"]] == [
            "query_lightning",
            "assess_line_risk",
            "query_grid_probability",
        ]
        other = ask("那 FDR-92 呢？", joint["context"])
        assert other["trace"][1]["result"]["data"]["risk_score"] == 0.5
        assert other["context"]["time"] == joint["context"]["time"]
        report = ask("生成 2026-06-15 12:45 双头第2头 预警报告 起报前一小时")
        assert "全网 雷电预警报告" in report["answer"]
        assert "calibration" not in report["answer"] and "priority=" not in report["answer"]
        assert "FDR-91" in report["answer"]
    for forbidden in (
        "FDR-",
        "2026-",
        "私有词",
        "0.6000",
        "csv-v2",
        "risk_score",
        "kA",
        "预警报告正文",
    ):
        assert forbidden not in str(wire)
    assert len(SLOT_TOOLS) == 7
    for t in SLOT_TOOLS:
        assert list(t["function"]["parameters"]["properties"]) == ["slot"]


@pytest.mark.parametrize("args", [{"slot": 2}, {"slot": True}, {"slot": 1, "time": "private"}])
def test_no_parameter_override(wire, monkeypatch, args):
    bad = AIMessage(content="", tool_calls=[dict(name="assess_line_risk", id="s", args=args)])
    monkeypatch.setattr(DeepSeekPlanner, "invoke", lambda self, m: bad)
    result = run_agent("2026-06-15 12:45 双头第2头 FDR-91 风险")
    assert (
        result["outcome"] == "error" and not result["trace"] and "private" not in result["answer"]
    )


def test_local_guards_and_budget(wire):
    for q in ("哪座杆塔风险最高？", "带电检修安全吗", "跳闸概率", "未来24小时安排巡检"):
        result = run_agent(q)
        assert result["outcome"] == "refused" and result["model_attempts"] == 0
        assert [t["tool"] for t in result["trace"]] == ["get_data_capabilities"]
    assert run_agent("2026-06-15 12:45 FDR-91 未来3.5小时风险")["outcome"] == "clarify"
    assert not wire
    result = run_agent("2026-06-15 12:45 双头第2头 FDR-91 联合研判 起报前一小时", max_iterations=3)
    assert result["outcome"] == "limit" and len(wire) == 3


def test_no_fallback_on_model_failure(wire, monkeypatch):
    def fail(self):
        raise RuntimeError("private details")

    monkeypatch.setattr(DeepSeekPlanner, "bind", fail)
    r = run_agent("2026-06-15 12:45 起一小时全域落雷")
    assert not r["ok"] and not r["trace"] and "private" not in str(r)
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "mock")
    with pytest.raises(ValueError):
        run_agent("2026-06-15 12:45 起一小时全域落雷")


def test_bad_endpoint(monkeypatch):
    for key, value in [
        ("MODEL", "test"),
        ("BASE_URL", "https://example.invalid"),
        ("API_KEY", "test"),
    ]:
        monkeypatch.setenv("LIGHTNING_AGENT_" + key, value)
    with pytest.raises(PlannerError):
        DeepSeekPlanner().bind()
