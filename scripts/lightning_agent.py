"""Run with python -m scripts.lightning_agent from the workspace root."""

import argparse
import json
from dataclasses import replace
from functools import lru_cache
from time import perf_counter
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langsmith import tracing_context

from agent import conversation
from agent.data_provider import (
    ROOT,
    DataError,
    ToolInputError,
    data_source,
    usage_note,
)
from agent.deepseek_planner import DeepSeekPlanner
from agent.evidence import PREDICTIONS, field_key
from agent.openai_planner import OpenAIPlanner, PlannerError, configured_planner
from agent.planner import Plan, RulePlanner, make_plan, offered_step
from agent.progress import emit as report_event
from agent.progress import reporting
from scripts.agent_tools import execute_tool

MODE = "本地规则规划"
ROLES = {
    "实况与历史": {"query_lightning"},
    "格点预测": {"query_grid_probability"},
    "线路研判": {"rank_risk_lines", "assess_line_risk"},
    "措施与报告": {"search_measures", "build_report"},
    "能力核查": {"get_data_capabilities"},
    "预测校验": {"get_data_capabilities"},
    "实时回放": {"query_lightning", "get_data_capabilities"},
}


class AgentState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    query: str
    previous: dict
    current_frame: str | None
    screen: str | None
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
    memory: conversation.Memory


class Assignment(TypedDict):
    name: str
    args: dict
    expected_field: tuple | None
    plan: Plan
    current_frame: str | None
    screen: str | None
    result: dict


def role_for(name, plan=None, state=None):
    if plan and name == "get_data_capabilities":
        if plan.action in ("verification", "threshold", "coverage", "labels"):
            return "预测校验"
        if plan.action == "playback":
            return "实时回放"
    if state and name == "query_lightning" and state.get("current_frame"):
        from agent.planner import TIME, requests_current

        if requests_current(state["query"]) and not TIME.search(state["query"]):
            return "实时回放"
    return next((role for role, names in ROLES.items() if name in names), "拒绝")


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
        try:
            result = execute_tool(job["name"], job["args"])
            if (
                job["name"] == "get_data_capabilities"
                and result["ok"]
                and job.get("plan")
                and data_source() == "local"
            ):
                from agent.desk_intents import annotate

                annotate(job["plan"], result, job.get("current_frame"), job.get("screen"))
            return {"result": result}
        except TimeoutError:
            return {"result": dict(ok=False, tool=job["name"], error="工具响应超时，请稍后重试。")}

    def verify(job):
        result = job["result"]
        expected = job.get("expected_field")
        report_event(
            "verification",
            tool=job["name"],
            agent=role,
            tool_ok=result["ok"],
            check_field=expected is not None,
        )
        if result["ok"] and expected is not None and field_key(result["data"]) != expected:
            return {
                "result": dict(
                    ok=False, tool=job["name"], error="同轮预测的版本或有效窗口不一致，已停止。"
                )
            }
        return {}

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
    args = (state["query"], state["previous"], state["current_frame"])
    plan = (
        conversation.plan_turn(*args, state["memory"])
        if data_source() == "local"
        else make_plan(*args)
    )
    if data_source() == "local" and state.get("screen") in (
        "ended",
        "stopped",
        "disconnected",
        "connecting",
    ):
        from agent.planner import TIME, requests_current

        if requests_current(state["query"]) and not TIME.search(state["query"]) and not plan.refuse:
            plan = Plan({}, [("get_data_capabilities", {})], action="playback")
    report_event(
        "plan",
        intent=plan.context.get("intent"),
        action=plan.action,
        steps=[dict(tool=name, agent=role_for(name, plan, state)) for name, _ in plan.steps],
        needs_input=bool(plan.prompt),
    )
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
            elif name == "build_report" and not caps["is_mock"] and not requested:
                decision = "clarify"
                problem = "请明确报告的预测产品和预测头，例如双头第 2 头。"
            elif requested and (
                (
                    caps.get("is_mock")
                    and requested["head"]
                    > caps.get("synthetic_heads", {}).get(requested["product"], 0)
                )
                or (
                    not caps.get("is_mock")
                    and requested["head"]
                    not in caps.get("available_heads", {}).get(requested["product"], [])
                )
            ):
                decision = "clarify"
                problem = "当前数据不支持该产品的预测头，请改选可用产品和预测头。"
    if problem:
        remaining = []
    reviewed = dict(
        row, decision=decision, reason=problem or ("继续取证" if remaining else "所需证据已齐")
    )
    report_event(
        "tool_finished",
        step=row["step"],
        tool=row["tool"],
        agent=row["agent"],
        ok=result["ok"],
        duration_ms=row["elapsed_ms"],
        decision=decision,
    )
    return dict(
        remaining=remaining,
        completed=completed,
        evidence=evidence,
        problem=problem,
        decision=decision,
        trace=[*state["trace"][:-1], reviewed],
    )


def build_graph(planner=None, emit=None):
    planner = planner or RulePlanner()
    workers = {role: build_worker(role) for role in [*ROLES, "拒绝"]}

    def publish(kind, **fields):
        if emit:
            emit(dict(type=kind, **fields))

    def prepare(state):
        publish("planning")
        update = decompose(state)
        plan = update["plan"]
        publish(
            "plan",
            context=plan.context,
            steps=[
                dict(step=i, agent=role_for(name, plan, state), tool=name, args=args)
                for i, (name, args) in enumerate(plan.steps, 1)
            ],
        )
        return update

    def check(state):
        update = review(state)
        publish("review", row=update["trace"][-1])
        return update

    def agent(state):
        if state["iterations"] >= state["max_iterations"]:
            return {
                "messages": [AIMessage(content="已达到最大工具调用轮次，停止执行。")],
                "status": "max_iterations",
                "decision": "limit",
            }
        publish("dispatch" if state["remaining"] or offered_step(state) else "answering")
        try:
            report_event("planning", iteration=state["iterations"] + 1)
            reply = planner.chat(state)
        except PlannerError as exc:
            return dict(
                messages=[AIMessage(content=str(exc))],
                iterations=state["iterations"] + 1,
                status="answered",
                decision="stop",
                problem=str(exc),
            )
        if len(reply.tool_calls) > 1:
            return {
                "messages": [AIMessage(content="每轮只允许一项子任务，已停止执行。")],
                "iterations": state["iterations"] + 1,
                "status": "answered",
                "decision": "stop",
                "problem": "并行工具请求超出单轮预算。",
            }
        update = {}
        if option := offered_step(state):
            plan = state["plan"]
            report_event("optional_step", tool=option[0], selected=bool(reply.tool_calls))
            if reply.tool_calls:
                update["plan"] = replace(plan, steps=[*plan.steps, option], optional_step=None)
                update["remaining"] = [option]
            last = dict(
                state["trace"][-1],
                decision="continue" if reply.tool_calls else "finish",
                reason="按需补查走廊概率" if reply.tool_calls else "已完成线路研判，无需补查",
            )
            update["trace"] = [*state["trace"][:-1], last]
        return {
            **update,
            "messages": [reply],
            "iterations": state["iterations"] + 1,
            "status": "tool_calls" if reply.tool_calls else "answered",
        }

    def tools(state):
        (call,) = state["messages"][-1].tool_calls
        start = perf_counter()
        role = role_for(call["name"], state["plan"], state)
        publish(
            "tool_start",
            step=len(state["trace"]) + 1,
            agent=role,
            tool=call["name"],
            args=call["args"],
        )
        report_event("tool_started", step=len(state["trace"]) + 1, tool=call["name"], agent=role)
        # Compare with this turn's first verified forecast before recording a ToolMessage.
        expected = None
        if call["name"] in PREDICTIONS:
            expected = next(
                (field_key(ev["data"]) for ev in state["evidence"] if ev["tool"] in PREDICTIONS),
                state["plan"].expected_field,
            )
        job = workers[role].invoke(
            {
                "name": call["name"],
                "args": call["args"],
                "expected_field": expected,
                "plan": state["plan"],
                "current_frame": state["current_frame"],
                "screen": state.get("screen"),
            }
        )
        result = job["result"]
        row = dict(
            step=len(state["trace"]) + 1,
            iteration=state["iterations"],
            agent=role,
            mode=getattr(planner, "mode", MODE),
            subgraph=role,
            parent_agent="主智能体",
            child_agent=role,
            tool=call["name"],
            tool_call_id=call["id"],
            args=call["args"],
            result=result,
            elapsed_ms=round((perf_counter() - start) * 1000, 3),
        )
        publish("tool_end", row=row)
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
    graph.add_node("decompose", prepare)
    graph.add_node("review", check)
    graph.add_edge(START, "decompose")
    graph.add_edge("decompose", "agent")
    graph.add_conditional_edges("agent", route, {"tools": "tools", END: END})
    graph.add_edge("tools", "review")
    graph.add_edge("review", "agent")
    return graph.compile()


@lru_cache(maxsize=1)
def default_graph():
    return build_graph()


def run_agent(
    query: str,
    *,
    context=None,
    current_frame=None,
    screen=None,
    max_iterations=6,
    graph=None,
    planner=None,
    progress=None,
    emit=None,
):
    if type(max_iterations) is not int or not 1 <= max_iterations <= 20:
        raise ToolInputError("最大规划轮次应为 1 到 20 的整数。")
    if not isinstance(query, str) or not query.strip() or len(query) > 500:
        raise ToolInputError("请输入 1 到 500 个字符的问题。")
    mock = data_source() == "mock"
    note = usage_note()
    choice = configured_planner(planner)
    if choice not in ("rule", "openai", "deepseek"):
        raise ToolInputError("规划器配置无效，请选择 rule、openai 或 deepseek。")
    if choice == "deepseek" and mock:
        raise ToolInputError("DeepSeek 真实教学问答需要 local 数据源。")
    planners = {"openai": OpenAIPlanner, "deepseek": DeepSeekPlanner}
    external = planners[choice]() if choice in planners and graph is None else None
    active = graph or (build_graph(external, emit) if external or emit else default_graph())
    memory = conversation.recall(context or {}) if not mock else conversation.Memory()
    with tracing_context(enabled=False), reporting(progress):
        report_event("started", planner=choice, data_source=data_source())
        state = active.invoke(
            {
                "messages": [
                    SystemMessage(content="只引用工具观测，缺参追问。" + note),
                    HumanMessage(content=query),
                ],
                "query": query,
                "trace": [],
                "previous": context or {},
                "memory": memory,
                "current_frame": current_frame,
                "screen": screen,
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
    context = plan.context.copy() if outcome in ("answered", "clarify", "partial") else {}
    if outcome == "clarify" and state["problem"]:
        for k in ("head", "valid_start", "valid_end"):
            context.pop(k, None)
    if outcome == "answered" and context.get("intent") == "lightning" and trace:
        # Carry only the verified observation window across turns.
        last = trace[-1]["result"]
        if last["tool"] == "query_lightning" and not context.get("observation_windows"):
            context["end_time"] = last["data"]["end_time"]
            context["start_time"] = last["data"]["start_time"]
    mode = external.mode if external else MODE
    label = "模拟" if mock else "本地历史"
    if not mock and any(item["tool"] in PREDICTIONS for item in state["evidence"]):
        label = (
            "本地预测与观测"
            if any(item["tool"] == "query_lightning" for item in state["evidence"])
            else "本地预测"
        )
    result = dict(
        ok=ok,
        planner=choice if external else "rule",
        model_attempts=external.attempts if external else 0,
        model_responses=external.responses if external else 0,
        rendering=external.render if external else "local",
        query=query,
        mode=mode,
        is_mock=mock,
        iterations=state["iterations"],
        max_iterations=max_iterations,
        status=state["status"],
        outcome=outcome,
        context=context,
        plan=[
            dict(
                step=i,
                subgraph=role_for(name, plan, state),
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
        answer=f"【{label} · {mode}】\n" + answer + ("\n" + note if note not in answer else ""),
    )
    if not mock:
        conversation.finish(result, state)
        from agent.desk_intents import replay_note
        from agent.planner import TIME, requests_current

        if plan.action == "batch_report" and outcome == "limit":
            done = [
                t["args"]["line_id"]
                for t in trace
                if t["result"]["ok"] and t["tool"] == "query_lightning"
            ]
            todo = [line for line in plan.targets if line not in done]
            result["answer"] += (
                "\n已取实况："
                + ("、".join(done) or "无")
                + "。尚未取实况："
                + ("、".join(todo) or "无")
                + "。本轮未完成报告，请分批查询。"
            )
        if (
            requests_current(query)
            and not TIME.search(query)
            and outcome == "answered"
            and plan.action != "playback"
            and current_frame
        ):
            note = replay_note(current_frame, screen)
            result["replay_note"] = note
            if not trace or trace[-1]["tool"] != "build_report":
                answer = result["answer"]
                if answer.startswith("【") and "RulePlanner" in answer.partition("\n")[0]:
                    header, _, answer = answer.partition("\n")
                    note = header + "\n" + note
                result["answer"] = note + "\n\n" + answer
        if (
            plan.action == "verification"
            and trace
            and trace[-1]["result"].get("data", {}).get("verification", {}).get("unavailable")
        ):
            result.update(ok=False, outcome="error", context=context or {})

    if trace:
        trace[-1]["final_answer"] = result["answer"]
    return result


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
    parser = argparse.ArgumentParser(description="雷电研判，默认离线规则规划")
    parser.add_argument(
        "--planner",
        choices=("rule", "openai", "deepseek"),
        help="openai 用于模拟，deepseek 用于本地教学数据",
    )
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
        try:
            result = run_agent(
                q, context=context, max_iterations=args.max_iterations, planner=args.planner
            )
        except (DataError, ToolInputError) as exc:
            parser.error(str(exc))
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
