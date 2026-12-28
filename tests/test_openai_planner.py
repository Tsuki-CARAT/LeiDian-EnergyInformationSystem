"""Issue #19. Synthetic responses only. The SDK test uses a loopback server."""

import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage

from agent import openai_planner as external
from realtime.replay_gateway import app
from scripts.agent_tools import CORE_TOOLS
from scripts.lightning_agent import run_agent

T = "2026-06-01 08:00"
LINE = "MOCK-LINE-001"
Q = f"{T} {LINE} 风险"
ARGS = dict(line_id=LINE, time=T)
RISK = "assess_line_risk"
JOINT = "query_lightning assess_line_risk query_grid_probability".split()


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    for prefix in ("LIGHTNING_AGENT_", "OPENAI_"):
        for key in ("MODEL", "BASE_URL", "API_KEY", "PLANNER"):
            monkeypatch.delenv(prefix + key, raising=False)
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "mock")
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LIGHTNING_AGENT_PLANNER", "openai")
    (tmp_path / "measures_library.csv").write_text(
        "measure_id,category,measure_text,applicable_voltage,citation,priority\n"
        "TEST1,接地,LOCAL_ONLY,10kV,TEST_REF,1\n",
        encoding="utf-8",
    )
    (tmp_path / "regulations_index.csv").write_text(
        "reg_id,title,code\nREG1,合成,TEST_REF\n", encoding="utf-8"
    )


def configure(monkeypatch, prefix="LIGHTNING_AGENT_"):
    # Ephemeral, non-working configuration. No requests leave the test process.
    key = uuid4().hex
    for k, v in dict(MODEL=uuid4().hex, BASE_URL="https://example.invalid/v1", API_KEY=key).items():
        monkeypatch.setenv(prefix + k, v)
    return key


def call(name=RISK, args=None, identifier="step-1"):
    return AIMessage(
        content="", tool_calls=[dict(name=name, args=ARGS if args is None else args, id=identifier)]
    )


@pytest.fixture
def scripted(monkeypatch):
    configure(monkeypatch)

    class Fake:
        def __init__(self):
            self.queue = []
            self.messages = []

        def bind_tools(self, tools):
            assert {t["function"]["name"] for t in tools} == set(CORE_TOOLS)
            return self

        def invoke(self, messages):
            self.messages.append(messages)
            action = self.queue.pop(0)
            if isinstance(action, Exception):
                raise action
            return action

    stub = Fake()
    monkeypatch.setattr(external, "ChatOpenAI", lambda **kwargs: stub)
    return stub


def test_default_rule_and_missing_configuration(monkeypatch):
    r = run_agent(Q)
    assert not r["ok"] and "数据不可用" in r["answer"] and not r["trace"]
    assert r["planner"] == "openai" and r["model_attempts"] == 0
    monkeypatch.delenv("LIGHTNING_AGENT_PLANNER")
    configure(monkeypatch)
    r = run_agent(Q)
    assert r["planner"] == "rule" and r["ok"] and r["mode"] == "本地规则规划"


@pytest.mark.parametrize("key", ["MODEL", "BASE_URL", "API_KEY"])
def test_no_cross_provider_configuration(monkeypatch, key):
    configure(monkeypatch)
    configure(monkeypatch, "OPENAI_")
    monkeypatch.delenv("LIGHTNING_AGENT_" + key)
    with pytest.raises(external.PlannerError):
        external.settings()


@pytest.mark.parametrize(
    "query",
    [
        "带电作业可以吗",
        "跳闸概率",
        "单基杆塔风险",
        "杆塔编号 3 的风险",
        "逐小时预报",
        "未来 24 小时能巡检吗",
    ],
)
def test_boundaries_are_local_even_without_key(query):
    r = run_agent(query)
    assert r["outcome"] == "refused" and r["model_attempts"] == 0
    assert [s["tool"] for s in r["trace"]] == ["get_data_capabilities"]
    assert "可" in r["answer"] and "2 km" in r["answer"]


@pytest.mark.parametrize("message", ["FDR-05 风险", "线路风险", "格点2307概率", "生成报告"])
def test_missing_slots_precede_network(message, scripted):
    r = run_agent(message)
    assert r["outcome"] == "clarify" and not r["trace"] and not scripted.messages


@pytest.mark.parametrize(
    "response",
    [
        call("unregistered"),
        call("build_report", dict(time=T)),
        call(args=dict(ARGS, time="2026-06-01 09:00")),
        call(args=dict(ARGS, line_id="MOCK-LINE-002")),
        call(args=dict(ARGS, cell_id=1)),
        call(args=dict(ARGS, forecast=dict(product="3h_8", head=True))),
        call(identifier=""),
        call(identifier=None),
        AIMessage(content="红色风险 999"),
        AIMessage(content="", tool_calls=call().tool_calls * 2),
        AIMessage(
            content="", invalid_tool_calls=[dict(name=RISK, args="{", id="bad", error="bad")]
        ),
    ],
)
def test_invalid_action_never_reaches_a_tool(scripted, response):
    scripted.queue = [response]
    r = run_agent(Q)
    assert not r["ok"] and r["outcome"] == "error" and not r["trace"] and not r["evidence"]
    assert "999" not in r["answer"] and r["model_attempts"] == 1


@pytest.mark.parametrize(
    "exc,reason", [(TimeoutError("private"), "超时"), (RuntimeError("private"), "接口")]
)
def test_remote_failure_sanitized(scripted, exc, reason):
    scripted.queue = [exc]
    r = run_agent(Q)
    assert r["outcome"] == "error" and "数据不可用" in r["answer"] and reason in r["answer"]
    assert "private" not in str(r) and r["model_attempts"] == 1 and r["model_responses"] == 0


def test_wrong_final_claims_are_discarded(scripted):
    scripted.queue = [call(), AIMessage(content="2099-03-11 21:17 MOCK-LINE-777 红色风险 999")]
    r = run_agent(Q + " 原始内容不外发")
    assert r["ok"] and r["rendering"] == "discarded_draft"
    assert r["trace"][0]["result"]["summary"] in r["answer"]
    assert all(x not in r["answer"] for x in ("2099", "777", "红色风险", "999"))
    assert "原始内容不外发" not in str(scripted.messages)
    last = scripted.messages[-1][-1]
    assert isinstance(last, ToolMessage) and last.tool_call_id == "step-1"


def test_local_data_never_reaches_provider(scripted, monkeypatch):
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "local")
    r = run_agent("2026-06-15 11:45 至 12:45 全域落雷")
    assert r["outcome"] == "error" and not r["trace"] and not scripted.messages
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "mock")
    for line in ("FDR-05", "PRIVATE"):
        r = run_agent(T + " 线路风险", context=dict(line_id=line))
        assert not r["ok"] and not scripted.messages


def test_report_is_local_and_citations_never_sent(scripted):
    scripted.queue = [
        call("get_data_capabilities", {}),
        call("build_report", dict(time=T, lookback_minutes=60), "step-2"),
        AIMessage(content="伪造报告"),
    ]
    r = run_agent(T + " 生成报告 起报前一小时")
    assert r["ok"] and "伪造报告" not in str(r)
    assert r["trace"][-1]["result"]["data"]["markdown"] in r["answer"]
    assert "TEST_REF" in r["answer"]
    assert all(
        x not in str(scripted.messages)
        for x in ("TEST_REF", "LOCAL_ONLY", "TEST1", "markdown", "measures_library.csv")
    )


def test_measure_with_citation_and_corrupt_library(scripted, monkeypatch):
    scripted.queue = [call("search_measures", dict(query="接地")), AIMessage(content="E1")]
    r = run_agent("查询接地措施")
    assert r["ok"] and "TEST1 LOCAL_ONLY〔TEST_REF〕" in r["answer"]
    assert "LOCAL_ONLY" not in str(scripted.messages)
    original = CORE_TOOLS["search_measures"]

    def corrupt(**kwargs):
        result = original(**kwargs)
        del result["data"]["items"][0]["citation"]
        return result

    monkeypatch.setitem(CORE_TOOLS, "search_measures", corrupt)
    scripted.queue = [call("search_measures", dict(query="接地"))]
    r = run_agent("查询接地措施")
    assert r["outcome"] == "error" and "LOCAL_ONLY" not in r["answer"]


def test_duplicate_id_and_limit(scripted):
    start = "2026-06-01T07:00:00+08:00"
    end = "2026-06-01T08:00:00+08:00"
    first = call("query_lightning", dict(start_time=start, end_time=end, line_id=LINE))
    scripted.queue = [first, call()]
    r = run_agent(Q + " 联合研判 起报前一小时")
    assert not r["ok"] and len(r["trace"]) == 1 and "编号" in r["answer"]
    scripted.queue = [
        first,
        call(identifier="second"),
        call("query_grid_probability", ARGS, "third"),
    ]
    r = run_agent(Q + " 联合研判 起报前一小时", max_iterations=3)
    assert r["outcome"] == "limit" and r["model_attempts"] == 3 and len(r["trace"]) == 3


@pytest.fixture
def endpoint(monkeypatch):
    bodies = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            assert self.path == "/v1/chat/completions"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            bodies.append(body)
            payload = json.dumps(self.server.respond(body, len(bodies) - 1)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield server, bodies
        finally:
            server.shutdown()
            worker.join()


def test_real_sdk_wire_format_on_loopback(monkeypatch, endpoint):
    secret = configure(monkeypatch, "OPENAI_")
    server, bodies = endpoint
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")

    def respond(body, index):
        tasks = json.loads(body["messages"][1]["content"])
        message = dict(role="assistant", content="E1 E2 E3")
        if index < 3:
            function = dict(name=JOINT[index], arguments=json.dumps(tasks[index]["args"]))
            message.update(
                content=None,
                tool_calls=[dict(id=f"call{index}", type="function", function=function)],
            )
        return dict(
            id="synthetic",
            object="chat.completion",
            created=0,
            model=body["model"],
            choices=[
                dict(
                    index=0,
                    message=message,
                    finish_reason="tool_calls" if index < 3 else "stop",
                )
            ],
        )

    server.respond = respond
    with TestClient(app) as c:
        assert c.get("/api/tools").json()["planner"] == "openai"
        first = c.post("/api/chat", json=dict(message=LINE + " 风险")).json()
        assert first["outcome"] == "clarify" and not bodies
        r = c.post(
            "/api/chat",
            json=dict(
                message=T + " 双头未来3小时，结合前一小时实况。不要外发", context=first["context"]
            ),
        ).json()
    assert r["outcome"] == "answered", r["answer"]
    assert len(bodies) == r["model_attempts"] == r["model_responses"] == 4
    assert r["rendering"] == "verified_refs" and "OpenAIPlanner" in r["mode"]
    assert [row["tool"] for row in r["trace"]] == JOINT
    assert all("OpenAIPlanner" in row["mode"] for row in r["trace"])
    for i, body in enumerate(bodies):
        assert body["temperature"] == 0 and len(body["tools"]) == 7
        assert {t["function"]["name"] for t in body["tools"]} == set(CORE_TOOLS)
        assert [m["tool_call_id"] for m in body["messages"] if m["role"] == "tool"] == [
            f"call{j}" for j in range(i)
        ]
    assert all(
        x not in str(bodies)
        for x in ("不要外发", "total_strokes", "risk_score", "sources", "hotspots", secret)
    )
    assert secret not in str(r)


@pytest.mark.parametrize("planner", ["rule", "openai"])
@pytest.mark.parametrize("field", ["risk_score", "risk_level", "summary", "line_id"])
def test_corrupt_claims_never_enter_a_reply(monkeypatch, scripted, field, planner):
    original = CORE_TOOLS[RISK]

    def changed(**args):
        result = original(**args)
        if field == "summary":
            result[field] += "未知线路风险为 999"
        else:
            result["data"][field] = {
                "risk_score": 0.99,
                "risk_level": "红",
                "line_id": "MOCK-LINE-003",
            }[field]
        return result

    monkeypatch.setitem(CORE_TOOLS, RISK, changed)
    scripted.queue = [call()]
    result = run_agent(Q, planner=planner)
    assert result["outcome"] == "error" and not result["evidence"]
    assert "未知线路风险" not in str(result)
    assert "data" not in result["trace"][0]["result"]


def test_early_finish_or_extra_tool_cannot_change_a_plan(scripted):
    for second in [
        call("build_report", dict(time=T), "extra"),
        AIMessage(content=""),
        TimeoutError(),
    ]:
        scripted.queue = [call(), second]
        result = run_agent(Q)
        assert not result["ok"] and result["outcome"] == "error"
        assert len(result["trace"]) == 1 and not result["context"]
        assert "风险分" not in result["answer"]


def test_invalid_grid_context_never_sent(scripted):
    for context in [dict(time="2026-06-01X08:00"), dict(time="2026-06-01 08:00:00.123456789")]:
        result = run_agent("格点 1 概率", context=context)
        assert not result["ok"] and not scripted.messages


def test_switch_line_uses_fresh_model_history(scripted):
    scripted.queue = [
        call(),
        AIMessage(content="E1"),
        call(args=dict(ARGS, line_id="MOCK-LINE-002")),
        AIMessage(content="E1"),
    ]
    r = run_agent(Q)
    switched = run_agent("那 MOCK-LINE-002 呢", context=r["context"])
    assert switched["ok"] and switched["trace"][0]["args"]["line_id"] == "MOCK-LINE-002"
    assert LINE not in str(scripted.messages[2:]) and LINE not in switched["answer"]
    assert len(scripted.messages[2]) == 2


def test_secret_free_errors_and_saved_trace(monkeypatch, tmp_path, scripted):
    from scripts.lightning_agent import save_results

    secret = configure(monkeypatch)
    scripted.queue = [RuntimeError(secret)]
    monkeypatch.setattr("scripts.lightning_agent.ROOT", tmp_path)
    r = run_agent(Q)
    save_results(r)
    saved = (tmp_path / "results/agent_trace.json").read_text(encoding="utf-8")
    assert secret not in saved and "example.invalid" not in saved and "OpenAIPlanner" in saved


@pytest.fixture(params=["rule", "openai"])
def ask(request, monkeypatch, scripted):
    monkeypatch.setenv("LIGHTNING_AGENT_PLANNER", request.param)

    def decide(messages):
        scripted.messages.append(messages)
        tasks = json.loads(messages[1].content)
        index = (len(messages) - 2) // 2
        if index == len(tasks):
            refs = " ".join(f"E{i + 1}" for i in range(index))
            return AIMessage(
                content="分段 " + refs
                if index == 2 and tasks[0]["goal"] == external.GOALS[RISK]
                else refs
            )
        task = tasks[index]
        if task.get("optional"):
            observation = json.loads(messages[-1].content)
            if not observation["has_exposure"]:
                return AIMessage(content="E1")
        name = next(n for n, goal in external.GOALS.items() if goal == task["goal"])
        return call(name, task["args"], f"action-{index}")

    monkeypatch.setattr(scripted, "invoke", decide)
    with TestClient(app) as client:

        def send(message, context=None):
            response = client.post("/api/chat", json=dict(message=message, context=context or {}))
            response.raise_for_status()
            return response.json()

        yield send


@pytest.mark.parametrize(
    "work",
    [
        "带电进行检修风险如何？",
        "带 电 状态下可以开展线路检修吗？",
        "操作时设备仍带电，安全吗？",
        "检修时能否不停电？",
        "带电进行现场施工作业",
    ],
)
def test_work_refusal_precedes_slots_and_inherited_risk(ask, work):
    first = ask(Q)
    assert first["outcome"] == "answered" and first["trace"][0]["tool"] == RISK
    for result in (ask(f"{T} {LINE} {work}"), ask(work, first["context"])):
        assert result["outcome"] == "refused" and result["model_attempts"] == 0
        assert [row["tool"] for row in result["trace"]] == ["get_data_capabilities"]
        assert "可改问" in result["answer"] and "风险分" not in result["answer"]


@pytest.mark.parametrize(
    "tool,question,outcome",
    [
        (RISK, Q, "error"),
        (RISK, Q + " 联合研判 起报前一小时", "partial"),
        ("query_grid_probability", Q + " 联合研判 起报前一小时", "partial"),
        ("rank_risk_lines", T + " 排行", "error"),
        ("build_report", T + " 报告 起报前一小时", "error"),
    ],
)
def test_window_claims_checked_before_trace(ask, monkeypatch, tool, question, outcome):
    original = CORE_TOOLS[tool]

    def corrupt(**kwargs):
        result = original(**kwargs)
        if tool == "build_report":
            result["data"]["evidence"][0]["caveats"].append("2099 错误说明")
        else:
            result["caveats"][-1] = "第 1 头，2099 年窗口"
        return result

    q = question + " 双头未来 3 小时"
    clean = ask(q)
    assert clean["outcome"] == "answered" and "第 2 头" in clean["answer"]
    monkeypatch.setitem(CORE_TOOLS, tool, corrupt)
    r = ask(q)
    assert r["outcome"] == outcome
    # Check the injected year everywhere, without matching random hex tool-call IDs.
    assert not re.search(r"\b2099\b", str(r), re.ASCII)
    assert not r["trace"][-1]["result"]["ok"]
    if tool == "query_grid_probability":
        assert "第 2 头" in r["answer"] and "11:00:00+08:00" in r["answer"]


@pytest.mark.parametrize(
    "change", ["missing", "extra", "order", "line", "score", "level", "exposure"]
)
def test_report_rejects_table_disagreement(ask, monkeypatch, change):
    original = CORE_TOOLS["build_report"]

    def corrupt(**kwargs):
        result = original(**kwargs)
        lines = result["summary"].splitlines()
        i = next(i for i, line in enumerate(lines) if line.startswith("|MOCK-LINE-"))
        if change == "missing":
            lines.pop(i)
        elif change == "extra":
            lines.insert(i, lines[i])
        elif change == "order":
            lines[i], lines[i + 1] = lines[i + 1], lines[i]
        else:
            fields = lines[i].split("|")
            col, value = {
                "line": (1, "MOCK-LINE-999"),
                "score": (2, "0.9999"),
                "level": (3, "红" if fields[3] != "红" else "蓝"),
                "exposure": (4, "999/999"),
            }[change]
            fields[col] = value
            lines[i] = "|".join(fields)
        result["summary"] = result["data"]["markdown"] = "\n".join(lines)
        return result

    monkeypatch.setitem(CORE_TOOLS, "build_report", corrupt)
    r = ask(Q + " 生成报告 起报前一小时")
    assert r["outcome"] == "error" and "## 三、" not in str(r)
    assert [e["tool"] for e in r["evidence"]] == ["get_data_capabilities"]


def test_observation_drives_optional_action_and_section_choice(ask, scripted):
    pending = ask(LINE + " 风险，按需补查走廊概率")
    assert pending["outcome"] == "clarify" and not scripted.messages
    stop = ask(T, pending["context"])
    more = ask(Q + " 双头未来3小时，按需补查走廊概率 私有文字")
    assert stop["outcome"] == more["outcome"] == "answered"
    assert [s["tool"] for s in stop["plan"]] == [RISK]
    assert [s["tool"] for s in more["plan"]] == [RISK, JOINT[-1]]
    assert more["completed_steps"] == [1, 2]
    assert more["trace"][0]["args"] == more["trace"][1]["args"]
    assert more["trace"][0]["decision"] == "continue"
    assert stop["trace"][0]["decision"] == "finish"
    if more["planner"] == "openai":
        assert more["rendering"] == "verified_sections"
        assert "【线路研判 E1】" in more["answer"] and "【格点概率 E2】" in more["answer"]
        for messages, exposed in zip(scripted.messages[1::2], [False, True], strict=True):
            assert json.loads(messages[-1].content) == dict(
                ref="E1", verified=True, has_exposure=exposed
            )
            assert json.loads(messages[1].content)[1]["optional"] is True
        assert all(
            x not in str(scripted.messages)
            for x in ("私有文字", "exposed_towers", "risk_score", "LOCAL_ONLY")
        )
    switched = ask("那 MOCK-LINE-002 呢", more["context"])
    assert [s["tool"] for s in switched["trace"]] == [RISK]


@pytest.mark.parametrize(
    "action",
    [
        call(JOINT[-1], dict(ARGS, line_id="MOCK-LINE-002"), "second"),
        call("build_report", dict(time=T), "second"),
        AIMessage(content="E2"),
    ],
)
def test_optional_step_has_no_extra_authority(scripted, action):
    scripted.queue = [call(), action]
    result = run_agent(Q + " 按需补查走廊概率")
    assert result["outcome"] == "error" and len(result["trace"]) == 1


def test_optional_step_is_a_model_choice_not_a_forced_rule(scripted):
    # Same verified observation, different legal proposals.
    query = Q + " 按需补查走廊概率"
    scripted.queue = [call(), AIMessage(content="E1")]
    stop = run_agent(query)
    scripted.queue = [call(), call(JOINT[-1], ARGS, "second"), AIMessage(content="E1 E2")]
    more = run_agent(query)
    assert stop["ok"] and more["ok"] and len(stop["trace"]) == 1 and len(more["trace"]) == 2
    assert stop["trace"][0]["result"] == more["trace"][0]["result"]
