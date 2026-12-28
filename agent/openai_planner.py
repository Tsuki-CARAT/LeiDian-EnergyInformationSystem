"""Opt-in planning over synthetic slots. Never pass the graph's raw messages to a provider."""

import json
import os
import re
from urllib.parse import urlsplit

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_openai import ChatOpenAI
from openai import APIStatusError, APITimeoutError
from pydantic import ValidationError

from agent.data_provider import DAY, END, MAX_CELL_ID, DataError, data_source, parse_time, provider
from agent.planner import TIME, RulePlanner, offered_step, render_evidence
from agent.progress import emit
from scripts.agent_tools import TOOL_INPUTS, TOOL_SCHEMAS


def tool_definition(name):
    tool = convert_to_openai_tool(TOOL_INPUTS[name])
    tool["function"].update(name=name, description=TOOL_SCHEMAS[name]["description"])
    return tool


LC_TOOLS = [tool_definition(name) for name in TOOL_INPUTS]

SYSTEM = """你是教学模拟雷电研判规划器。只处理结构化任务，每轮选择一个已绑定工具。
按任务顺序取证，已完成的任务不重复。严格使用给出的参数，不改变线路、格点、时间或预测头。
缺参须追问。带电作业、跳闸概率、单塔定位、超范围逐小时预报先核对能力再拒答。
2 km 格点不能定位单塔，数据仅供教学，不用于生产。数字、时间、线路、等级、概率仅来自本轮工具。
措施必须来自 search_measures 并逐项带出处，报告只能来自 build_report。
如有 optional 目标，根据已核验的 has_exposure 判断是否补查走廊概率。有暴露时优先补查，
否则可仅用现有证据结束。未显式标为 optional 的目标全部必做。
结束时按顺序回复全部证据编号，以空格分隔。实况、线路、格点的多项结果可选分段组织，
例如“分段 E1 E2”，否则用“E1 E2”。正文由本地核验后生成。"""

GOALS = {
    "query_lightning": "统计时段内的实况落雷",
    "query_grid_probability": "查询格点概率",
    "assess_line_risk": "研判指定线路的风险",
    "rank_risk_lines": "按风险对线路排名",
    "search_measures": "查找有出处的防雷措施",
    "get_data_capabilities": "核对可用数据及能力",
    "build_report": "生成带证据的预警报告",
}


class PlannerError(Exception):
    """Only fixed, public error messages can cross the planner boundary."""


def configured_planner(override=None):
    value = override if override is not None else os.getenv("LIGHTNING_AGENT_PLANNER", "rule")
    return value.strip().lower() if isinstance(value, str) else "invalid"


def settings():
    # Never combine a key from one service with a URL from a different configuration.
    keys = ("MODEL", "BASE_URL", "API_KEY")
    for prefix in ("LIGHTNING_AGENT_", "OPENAI_"):
        model, url, key = (os.getenv(prefix + k, "").strip() for k in keys)
        if not any((model, url, key)):
            continue
        if not all((model, url, key)):
            break
        parsed = urlsplit(url)
        loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.query
            or parsed.fragment
            or not (parsed.scheme == "https" or (parsed.scheme == "http" and loopback))
        ):
            raise PlannerError("数据不可用，模型服务地址无效。")
        return dict(model=model, base_url=url, api_key=key)
    raise PlannerError("数据不可用，模型、服务地址和密钥须在同一组环境变量中完整配置。")


def normalized(name, args):
    return TOOL_INPUTS[name].model_validate(args).model_dump()


def safe_tasks(steps):
    """Construct only typed mock tasks. Reject free text even in client-owned context."""
    tasks = []
    for name, args in steps:
        try:
            values = normalized(name, args)
            for field in ("time", "start_time", "end_time"):
                raw = values.get(field)
                if raw is None:
                    continue
                # datetime.fromisoformat also accepts arbitrary Unicode separators.
                if not TIME.fullmatch(raw) or not raw.isascii() or re.search(r"\.\d{7}", raw):
                    raise ValueError
                dt = parse_time(raw)
                if not DAY <= dt < END and not (field == "end_time" and dt == END):
                    raise ValueError
            line = values.get("line_id")
            if line is not None and (
                not re.fullmatch(r"MOCK-LINE-[0-9]{3}", line) or line not in provider().lines
            ):
                raise ValueError
            if values.get("query") not in (None, "接地", "避雷器", "绝缘", "巡视"):
                raise ValueError
        except (ValueError, TypeError, OverflowError, DataError):
            if args.get("cell_id") is not None and (
                type(args["cell_id"]) is not int or not 0 <= args["cell_id"] <= MAX_CELL_ID
            ):
                raise PlannerError(f"格点编号必须为 0 到 {MAX_CELL_ID} 的整数。") from None
            raise PlannerError("数据不可用，请核对模拟时间范围、线路编号和查询参数。") from None
        tasks.append(
            dict(goal=GOALS[name], args={k: values[k] for k in args if values[k] is not None})
        )
    return tasks


def model_messages(state, tasks):
    # Rebuild the protocol from trusted slots and a minimal synthetic observation.
    # Even in mock mode a report or a measure can contain text from the local library.
    messages = [
        SystemMessage(content=SYSTEM),
        HumanMessage(content=json.dumps(tasks, ensure_ascii=False)),
    ]
    for index, row in enumerate(state["trace"], 1):
        identifier = row["tool_call_id"]
        call = dict(name=row["tool"], args=tasks[index - 1]["args"], id=identifier)
        messages.append(AIMessage(content="", tool_calls=[call]))
        observation = {"ref": f"E{index}", "verified": True}
        if row["tool"] == "assess_line_risk" and offered_step(state):
            observation["has_exposure"] = row["result"]["data"]["exposed_towers"] > 0
        messages.append(
            ToolMessage(content=json.dumps(observation), name=row["tool"], tool_call_id=identifier)
        )
    return messages


class OpenAIPlanner:
    """One instance per user turn. The model proposes actions, local policy authorizes them."""

    def __init__(self):
        self.bound = None
        self.attempts = 0
        self.responses = 0
        self.render = "local"

    @property
    def mode(self):
        if not self.attempts:
            return "OpenAIPlanner · 未调用模型"
        if self.responses < self.attempts:
            return "OpenAIPlanner · 模型请求失败"
        return "OpenAIPlanner · 兼容接口已响应，本地核验"

    def bind(self):
        return ChatOpenAI(**settings(), temperature=0, timeout=20, max_retries=0).bind_tools(
            LC_TOOLS
        )

    def invoke(self, messages):
        try:
            if self.bound is None:
                self.bound = self.bind()
            self.attempts += 1
            emit("model_started", attempt=self.attempts)
            try:
                reply = self.bound.invoke(messages)
            except Exception:
                emit("model_finished", attempt=self.attempts, ok=False)
                raise
            self.responses += 1
            emit("model_finished", attempt=self.attempts, ok=True)
            return reply
        except PlannerError:
            raise
        except (TimeoutError, APITimeoutError):
            raise PlannerError("数据不可用，模型请求超时，请稍后再试。") from None
        except APIStatusError as exc:
            reason = {
                401: "模型认证失败，请核对本机密钥。",
                402: "模型账户余额不足，请检查余额。",
                429: "模型请求过于频繁，请稍后再试。",
            }.get(exc.status_code, "模型服务请求失败，请核对服务地址与模型设置。")
            raise PlannerError(reason) from None
        except Exception:
            raise PlannerError("数据不可用，模型接口调用失败，请检查服务和配置。") from None

    def messages(self, state, option):
        if data_source() != "mock":
            raise PlannerError("数据不可用，外部规划仅开放模拟模式。本地历史请使用 RulePlanner。")
        tasks = safe_tasks(state["plan"].steps)
        if option:
            (extra,) = safe_tasks([option])
            tasks.append(dict(extra, optional=True))
        return model_messages(state, tasks)

    def check_args(self, call, expected, state):
        name = call["name"]
        try:
            if normalized(name, call["args"]) != normalized(name, expected):
                raise PlannerError("模型更改了查询参数或范围，拒绝执行。")
        except ValidationError:
            raise PlannerError("模型工具参数不符合接口规范，拒绝执行。") from None

    def chat(self, state):
        plan = state["plan"]
        if plan.prompt or plan.refuse or state["problem"]:
            return RulePlanner().chat(state)
        option = offered_step(state)
        reply = self.invoke(self.messages(state, option))
        if (
            not isinstance(reply, AIMessage)
            or reply.invalid_tool_calls
            or reply.additional_kwargs.get("function_call")
        ):
            raise PlannerError("数据不可用，模型响应或工具参数格式无效。")
        raw_calls = reply.additional_kwargs.get("tool_calls")
        if raw_calls is not None and (
            not isinstance(raw_calls, list) or len(raw_calls) != len(reply.tool_calls)
        ):
            raise PlannerError("数据不可用，模型工具调用格式不完整。")
        if len(reply.tool_calls) > 1:
            raise PlannerError("每轮只允许一个工具调用，已停止执行。")
        if not state["remaining"] and not (option and reply.tool_calls):
            if reply.tool_calls:
                raise PlannerError("工具计划已完成，拒绝追加调用。")
            if not isinstance(reply.content, str) or not reply.content.strip():
                raise PlannerError("数据不可用，模型未返回有效的结束消息。")
            refs = " ".join(f"E{i + 1}" for i in range(len(state["evidence"])))
            if (
                reply.content.strip() == f"分段 {refs}"
                and len(state["evidence"]) > 1
                and all(
                    ev["tool"] in {"query_lightning", "assess_line_risk", "query_grid_probability"}
                    for ev in state["evidence"]
                )
            ):
                self.render = "verified_sections"
                return AIMessage(content=render_evidence(state["evidence"], sections=True))
            if option:
                if reply.content.strip() != refs:
                    raise PlannerError("按需取证须选择补查或引用已核验证据结束。")
                self.render = "verified_refs"
                return AIMessage(content=render_evidence(state["evidence"]))
            self.render = "verified_refs" if reply.content.strip() == refs else "discarded_draft"
            # Do not try to validate free prose with a bag of numbers. Even real values
            # can be assigned to the wrong line. Never forward the provider's text.
            return RulePlanner().chat(state)
        if not reply.tool_calls:
            raise PlannerError("尚未完成取证，已拦截模型提前给出的答复。")
        call = reply.tool_calls[0]
        name, expected = option or state["remaining"][0]
        if call["name"] not in TOOL_INPUTS:
            raise PlannerError("模型请求了未注册工具，拒绝执行。")
        if call["name"] != name:
            raise PlannerError("工具超出当前任务权限或顺序不符，拒绝执行。")
        identifier = call.get("id")
        if (
            not isinstance(identifier, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", identifier)
            or any(row["tool_call_id"] == identifier for row in state["trace"])
        ):
            raise PlannerError("模型工具调用编号无效或重复，拒绝执行。")
        self.check_args(call, expected, state)
        return AIMessage(content="", tool_calls=[dict(id=identifier, name=name, args=expected)])
