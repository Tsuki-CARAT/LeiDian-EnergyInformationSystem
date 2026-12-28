"""DeepSeek selects tools using opaque positions. All slots and facts stay on this host."""

import json
import os
from urllib.parse import urlsplit

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI

from agent.data_provider import data_source
from agent.openai_planner import GOALS, LC_TOOLS, OpenAIPlanner, PlannerError, settings

# Expose the seven tool descriptions, never their business arguments or defaults.
SLOT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": tool["function"]["name"],
            "description": tool["function"]["description"],
            "parameters": {
                "type": "object",
                "properties": {"slot": {"type": "integer", "description": "本轮授权的任务序号"}},
                "required": ["slot"],
                "additionalProperties": False,
            },
        },
    }
    for tool in LC_TOOLS
]

PROMPT = """你是雷电教学研判的主智能体。用户需求已在本机去除具体参数。
理解本轮目标，选择最匹配的一个工具。只传入给定的整数 slot，线路、时间和范围由本机绑定。
每次最多调用一个工具，收到已核验证据后处理新的目标。即使工具相同，不同 slot 仍分别执行。
若标为可选，可补查走廊格点概率，或按已有证据结束。
收到结束指令后不要再调用工具，仅按顺序输出所有证据编号，空格分隔，如 E1 E2。
多项实况、线路和格点结果可选择分段表达，输出“分段 E1 E2”等，段落由本机填入核实的事实。
不得编写数字或推断等级。措施只引用措施库及出处，报告只能由报告工具生成。
不评估带电作业、跳闸概率、单塔位置或超范围预报。仅供教学。"""


def deepseek_settings():
    if not all(
        os.getenv("LIGHTNING_AGENT_" + k, "").strip() for k in ("MODEL", "BASE_URL", "API_KEY")
    ):
        raise PlannerError("请在本机 .env 中填写完整的智能体模型、地址和密钥。")
    config = settings()
    url = urlsplit(config["base_url"])
    if (
        url.scheme != "https"
        or url.netloc.lower() != "api.deepseek.com"
        or url.path.rstrip("/") not in ("", "/v1")
    ):
        raise PlannerError("请使用 DeepSeek 官方兼容接口的基础地址。")
    return config


class DeepSeekPlanner(OpenAIPlanner):
    @property
    def mode(self):
        if not self.attempts:
            return "本地处理 · 未调用模型"
        if self.responses < self.attempts:
            return "DeepSeek · 请求失败"
        return "DeepSeek · 本地核验"

    def bind(self):
        # Reconstruct only tool calls across rounds, without a reasoning transcript.
        return ChatOpenAI(
            **deepseek_settings(),
            temperature=0,
            timeout=25,
            max_retries=0,
            extra_body={"thinking": {"type": "disabled"}},
        ).bind_tools(SLOT_TOOLS)

    def messages(self, state, option):
        if data_source() != "local":
            raise PlannerError("DeepSeek 教学问答仅接受本地数据，请检查启动配置。")
        # Build from constants and ordinals. Neither raw state nor ToolMessage.content
        # from LangGraph is suitable for transmission to an external service.
        messages = [SystemMessage(content=PROMPT)]
        for index, row in enumerate(state["trace"], 1):
            name = row["tool"]
            call = dict(name=name, args={"slot": index}, id=f"call_{index}")
            messages.extend(
                [
                    HumanMessage(content=self.goal(name, index)),
                    AIMessage(content="", tool_calls=[call]),
                    ToolMessage(content=f"E{index} 已核验", name=name, tool_call_id=call["id"]),
                ]
            )
        step = option or (state["remaining"][0] if state["remaining"] else None)
        if step:
            prompt = self.goal(step[0], len(state["trace"]) + 1, bool(option))
            # Distinguish the analytic purpose without forwarding free text or data.
            purpose = {
                "compare": "核对同窗线路差异",
                "summary": "整理同窗线路表格",
                "explain": "解释同窗评分构成",
                "rank_reference": "复核排行首位线路",
            }.get(state["plan"].action)
            if purpose:
                prompt = json.dumps(dict(json.loads(prompt), 用途=purpose), ensure_ascii=False)
        else:
            prompt = "结束。按顺序引用全部已核验证据，禁止继续调用工具。"
        messages.append(HumanMessage(content=prompt))
        return messages

    @staticmethod
    def goal(name, index, optional=False):
        return json.dumps(
            {"目标": GOALS[name], "slot": index, "可选": optional}, ensure_ascii=False
        )

    def check_args(self, call, expected, state):
        slot = len(state["trace"]) + 1
        if type(call["args"].get("slot")) is not int or call["args"] != {"slot": slot}:
            raise PlannerError("模型返回了未授权的任务序号或额外参数，已停止。")
