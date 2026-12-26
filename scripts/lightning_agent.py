"""Run with python -m scripts.lightning_agent from the workspace root."""

import argparse
import json
from functools import lru_cache
from time import perf_counter
from typing import Annotated, TypedDict

from jsonschema import Draft202012Validator
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langsmith import tracing_context

from agent.data_provider import (
    ROOT,
    DataError,
    ToolInputError,
    align,
    data_source,
    parse_time,
    usage_note,
)
from agent.forecast import validity
from agent.planner import Plan, RulePlanner, make_plan
from scripts.agent_tools import TOOL_SCHEMAS, execute_tool

MODE = "RulePlanner · 离线规则验证，未调用大模型"
ROLES = {
    "实况与历史": {"query_lightning"},
    "格点预测": {"query_grid_probability"},
    "线路研判": {"rank_risk_lines", "assess_line_risk"},
    "措施与报告": {"search_measures", "build_report"},
    "能力核查": {"get_data_capabilities"},
}


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    query: str
    previous: dict
    current_frame: str | None
    iterations: int
    max_iterations: int
    plan: Plan
    remaining: list
    completed: list
    evidence: list
    decision: str
    problem: str
    trace: list
    status: str


class Assignment(TypedDict):
    name: str
    args: dict
    result: dict


def role_for(name):
    return next((role for role, names in ROLES.items() if name in names), "拒绝")


def matches_request(name, args, data):
    """Check returned scope and time, independently of the tool's echo of its inputs."""
    if name in {"assess_line_risk", "query_lightning", "query_grid_probability", "build_report"}:
        if data.get("line_id") != args.get("line_id"):
            return False
    if name == "query_lightning":
        return data.get("start_time") == parse_time(args["start_time"]).isoformat() and (
            not args.get("end_time")
            or data.get("end_time") == parse_time(args["end_time"]).isoformat()
        )
    if name == "get_data_capabilities":
        heads = data.get("synthetic_heads", {})
        return (
            isinstance(data.get("available_tools"), list)
            and isinstance(heads, dict)
            and all(type(n) is int for n in heads.values())
        )
    if "time" not in args:
        return True
    if data.get("frame_time") != align(parse_time(args["time"])).isoformat():
        return False
    if name == "query_grid_probability":
        if (
            data.get("cell_id") != args.get("cell_id")
            or not data["top_cells"]
            or not all(isinstance(row, dict) for row in data["top_cells"])
        ):
            return False
    if args.get("cell_id") is not None:
        if [row.get("cell_id") for row in data["top_cells"]] != [args["cell_id"]]:
            return False
    if forecast := args.get("forecast"):
        expected = {**forecast, **validity(args["time"], **forecast)}
        return all(data.get(k) == v for k, v in expected.items())
    return data.get("head") is None


def build_worker(role):
    """A specialist can only execute its own tools and return validated observations."""
    allowed = frozenset(ROLES.get(role, ()))

    def authorize(job):
        return "execute" if job["name"] in allowed else "deny"

    def deny(job):
        return {
            "result": dict(ok=False, tool=job["name"], error="工具未注册或超出子图权限，拒绝执行。")
        }

    def execute(job):
        return {"result": execute_tool(job["name"], job["args"])}

    def verify(job):
        output = job["result"]
        name = job["name"]
        if isinstance(output, dict) and output.get("tool") == name:
            if (
                output.get("ok") is False
                and isinstance(output.get("error"), str)
                and output["error"]
            ):
                return {"result": dict(tool=name, ok=False, error=output["error"])}
            if (
                output.get("ok") is True
                and isinstance(output.get("summary"), str)
                and output["summary"]
                and isinstance(output.get("sources"), list)
                and output["sources"]
                and all(isinstance(v, str) for v in output["sources"])
                and isinstance(output.get("caveats"), list)
                and all(isinstance(v, str) for v in output["caveats"])
                and isinstance(output.get("query"), dict)
                and all(output["query"].get(k) == v for k, v in job["args"].items())
                and Draft202012Validator(TOOL_SCHEMAS[name]["output"]).is_valid(output.get("data"))
                and matches_request(name, job["args"], output["data"])
            ):
                return {}
        return {
            "result": dict(
                ok=False, tool=name, error="工具返回缺少必要证据或查询条件不符，已停止。"
            )
        }

    graph = StateGraph(Assignment)
    graph.add_conditional_edges(START, authorize, {"execute": "execute", "deny": "deny"})
    graph.add_node("deny", deny)
    graph.add_node("execute", execute)
    graph.add_node("verify", verify)
    graph.add_edge("deny", END)
    graph.add_edge("execute", "verify")
    graph.add_edge("verify", END)
    return graph.compile(name=role)


def decompose(state):
    plan = make_plan(state["query"], state["previous"], state["current_frame"])
    return dict(
        plan=plan,
        remaining=plan.steps,
        completed=[],
        evidence=[],
        problem="",
        decision="clarify" if plan.prompt else "execute",
    )


def review(state):
    """Only accept evidence from this turn. Cancel downstream work on a missing prerequisite."""
    row = state["trace"][-1]
    result = row["result"]
    remaining = state["remaining"][1:]
    evidence = state["evidence"]
    completed = state["completed"]
    problem = ""
    if not result["ok"]:
        decision = "stop"
        problem = result["error"]
        if state["plan"].context.get("intent") == "joint" and evidence:
            decision = "partial"
            missing = (
                "线路风险和走廊格点概率" if row["tool"] == "assess_line_risk" else "走廊格点概率"
            )
            problem = f"缺少{missing}证据。{problem} 可单独查询该线路的实况落雷。"
    else:
        completed = [*completed, row["step"]]
        evidence = [*evidence, result]
        decision = "continue" if remaining else "finish"
        if row["tool"] == "get_data_capabilities" and remaining:
            name, args = remaining[0]
            caps = result["data"]
            requested = args.get("forecast")
            if name not in caps.get("available_tools", []):
                decision = "stop"
                problem = "能力核查显示预测与报告不可用，未生成报告。可改查实况落雷。"
            elif requested and requested["head"] > caps.get("synthetic_heads", {}).get(
                requested["product"], 0
            ):
                decision = "clarify"
                problem = "当前数据不支持该产品的预测头，请改选可用产品和预测头。"
    if problem:
        remaining = []
    reviewed = dict(
        row, decision=decision, reason=problem or ("继续取证" if remaining else "所需证据已齐")
    )
    return dict(
        remaining=remaining,
        completed=completed,
        evidence=evidence,
        problem=problem,
        decision=decision,
        trace=[*state["trace"][:-1], reviewed],
    )


def build_graph(planner=None):
    planner = planner or RulePlanner()
    workers = {role: build_worker(role) for role in [*ROLES, "拒绝"]}

    def agent(state):
        if state["iterations"] >= state["max_iterations"]:
            return {
                "messages": [AIMessage(content="已达到最大工具调用轮次，停止执行。")],
                "status": "max_iterations",
                "decision": "limit",
            }
        reply = planner.chat(state)
        if len(reply.tool_calls) > 1:
            return {
                "messages": [AIMessage(content="每轮只允许一项子任务，已停止执行。")],
                "iterations": state["iterations"] + 1,
                "status": "answered",
                "decision": "stop",
                "problem": "并行工具请求超出单轮预算。",
            }
        return {
            "messages": [reply],
            "iterations": state["iterations"] + 1,
            "status": "tool_calls" if reply.tool_calls else "answered",
        }

    def tools(state):
        (call,) = state["messages"][-1].tool_calls
        start = perf_counter()
        role = role_for(call["name"])
        job = workers[role].invoke({"name": call["name"], "args": call["args"]})
        result = job["result"]
        row = dict(
            step=len(state["trace"]) + 1,
            iteration=state["iterations"],
            agent=role,
            subgraph=role,
            tool=call["name"],
            tool_call_id=call["id"],
            args=call["args"],
            result=result,
            elapsed_ms=round((perf_counter() - start) * 1000, 3),
        )
        message = ToolMessage(
            content=json.dumps(result, ensure_ascii=False),
            name=call["name"],
            tool_call_id=call["id"],
        )
        return {"messages": [message], "trace": [*state["trace"], row]}

    def route(state):
        if state["messages"][-1].tool_calls and state["iterations"] <= state["max_iterations"]:
            return "tools"
        return END

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent)
    graph.add_node("tools", tools)
    graph.add_node("decompose", decompose)
    graph.add_node("review", review)
    graph.add_edge(START, "decompose")
    graph.add_edge("decompose", "agent")
    graph.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "review")
    graph.add_edge("review", "agent")
    return graph.compile()


@lru_cache(maxsize=1)
def default_graph():
    return build_graph()


def run_agent(query: str, *, context=None, current_frame=None, max_iterations=6, graph=None):
    if type(max_iterations) is not int or not 1 <= max_iterations <= 20:
        raise ToolInputError("最大规划轮次应为 1 到 20 的整数。")
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise ToolInputError("请输入 1 到 500 个字符的问题。")
    mock = data_source() == "mock"
    note = usage_note()
    with tracing_context(enabled=False):
        state = (graph or default_graph()).invoke(
            {
                "messages": [
                    SystemMessage(content=MODE + "。只引用工具观测，缺参追问。" + note),
                    HumanMessage(content=query),
                ],
                "query": query,
                "trace": [],
                "previous": context or {},
                "current_frame": current_frame,
                "iterations": 0,
                "max_iterations": max_iterations,
            },
            config={"recursion_limit": max_iterations * 3 + 5},
        )
    plan = state["plan"]
    trace = state["trace"]
    answer = state["messages"][-1].content
    ok = state["status"] == "answered" and (not state["problem"] or state["decision"] == "clarify")
    outcome = (
        "limit"
        if state["status"] == "max_iterations"
        else "partial"
        if state["decision"] == "partial"
        else "error"
        if not ok
        else "clarify"
        if state["decision"] == "clarify"
        else "refused"
        if plan.refuse
        else "answered"
    )
    context = plan.context.copy() if ok or outcome == "partial" else {}
    if outcome == "clarify" and state["problem"]:
        for k in ("head", "valid_start", "valid_end"):
            context.pop(k, None)
    if outcome == "answered" and context.get("intent") == "lightning" and trace:
        # Carry the actual window, including the tool's one-hour default, across turns.
        last = trace[-1]["result"]
        if last["tool"] == "query_lightning":
            context["end_time"] = last["data"]["end_time"]
            context["start_time"] = last["data"]["start_time"]
    return dict(
        ok=ok,
        query=query,
        mode=MODE,
        is_mock=mock,
        iterations=state["iterations"],
        max_iterations=max_iterations,
        status=state["status"],
        outcome=outcome,
        context=context,
        plan=[
            dict(
                step=i,
                subgraph=role_for(name),
                tool=name,
                args=args,
                status="completed"
                if i in state["completed"]
                else "failed"
                if i <= len(trace)
                else "skipped",
            )
            for i, (name, args) in enumerate(plan.steps, 1)
        ],
        completed_steps=state["completed"],
        evidence=[
            dict(
                step=t["step"],
                tool_call_id=t["tool_call_id"],
                tool=t["tool"],
                sources=t["result"]["sources"],
            )
            for t in trace
            if t["result"]["ok"]
        ],
        decision=state["decision"],
        trace=trace,
        sources=sorted({s for t in trace for s in t["result"].get("sources", [])}),
        answer=f"【{'模拟' if mock else '本地历史'} · {MODE}】\n"
        + answer
        + ("\n" + note if note not in answer else ""),
    )


def save_results(result):
    path = ROOT / "results"
    path.mkdir(exist_ok=True)
    (path / "agent_trace.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if result["ok"] and result["trace"] and result["trace"][-1]["tool"] == "build_report":
        (path / "risk_report.md").write_text(
            result["trace"][-1]["result"]["data"]["markdown"] + "\n", encoding="utf-8"
        )


def main():
    parser = argparse.ArgumentParser(description=MODE)
    parser.add_argument("question", nargs="?")
    parser.add_argument("--max-iterations", type=int, choices=range(1, 21), default=6)
    parser.add_argument("--interactive", action="store_true", help="在同一个终端连续追问")
    parser.add_argument(
        "--save", action="store_true", help="本地保存最近一次轨迹，报告另存为 Markdown"
    )
    args = parser.parse_args()
    try:
        local = data_source() == "local"
    except DataError as exc:
        parser.error(str(exc))
    if args.question is None:
        args.question = (
            "查询 2026-06-15 11:45 至 12:45 全域实况落雷，并统计 FDR-05 走廊落雷"
            if local
            else "2026-06-01 08:00 联合研判 MOCK-LINE-001 风险"
        )
    context = {}
    while True:
        try:
            q = input("问题（回车退出）> ") if args.interactive else args.question
        except (EOFError, KeyboardInterrupt):
            break
        if not q.strip():
            break
        result = run_agent(q, context=context, max_iterations=args.max_iterations)
        context = result["context"]
        print(result["answer"])
        print("轨迹", " → ".join(t["tool"] for t in result["trace"]) or "无工具调用")
        print(
            "状态",
            result["status"],
            result["outcome"],
            "来源",
            "、".join(result["sources"]) or "无",
        )
        if args.save:
            save_results(result)
        if not args.interactive:
            return 0 if result["ok"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
