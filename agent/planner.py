"""Offline planning for the first integration sprint. No remote model is called."""

import re
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from langchain_core.messages import AIMessage

from agent.data_provider import LIMIT, MAX_CELL_ID, STEP, ToolInputError, align, parse_time

TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d\d:\d\d)?")
LINE = re.compile(r"(?:MOCK-LINE-|FDR-)[A-Z0-9_-]+", re.I)
CELL = re.compile(
    r"(?:格点|网格|cell_id)\s*(?:编号\s*)?[=:：#为]?\s*"
    r"([^\s，。！？、,;；?!\u4e00-\u9fff]+|[零〇一二三四五六七八九十百千万负点]+)",
    re.I,
)
TOWER = re.compile(
    r"单塔|塔级|哪一?[基个座根些号]?\s*(?:杆)?塔|(?:第\s*)?\d+\s*号(?:杆)?塔"
    r"|杆塔.{0,6}(?:落雷|雷击|风险最高|风险排[名行])|风险最高的?杆塔"
)
OUTSIDE = re.compile(
    r"带电作业|跳闸|逐小时|未来\s*[\d一二三四五六七八九十]|第\s*\d+\s*(?:小时|h)|3h_8|1h_3h|3h×8|1h&3h|24\s*(?:小时|h).{0,8}(?:预报|预测|巡检)",
    re.I,
)


@dataclass
class Plan:
    context: dict
    steps: list
    prompt: str = ""
    refuse: str = ""


def parse_cell(query: str) -> int | str | None:
    """Keep malformed IDs intact for strict tool validation. Only omission means no ID."""
    match = CELL.search(TIME.sub("，", LINE.sub("，", query)))
    if not match:
        return None
    token = match[1]
    return int(token) if re.fullmatch(r"-?\d+", token) else token


def make_plan(query: str, previous: dict, current_frame: str | None = None) -> Plan:
    """Collect explicit slots, ask before guessing, and plan only supported actions."""
    q = query.strip()
    dates = TIME.findall(q)
    line = LINE.search(q)
    line_id = line[0].upper() if line else previous.get("line_id")
    if TOWER.search(q):
        target = line_id or "该线路"
        prefix = f"{dates[0]} " if dates else ""
        return Plan(
            {},
            [("get_data_capabilities", {})],
            refuse="已核对能力边界。2 km 格点无法定位单塔，也无法判断哪座杆塔风险最高。"
            f"可以改问“{prefix}{target} 的走廊风险如何？”",
        )
    if OUTSIDE.search(q):
        return Plan(
            {},
            [("get_data_capabilities", {})],
            refuse="已核对能力边界。当前无法提供此类判断。可改问模拟时刻的线路走廊风险或实况落雷。",
        )
    if re.search(r"能力|数据范围|能做什么|支持什么", q):
        return Plan({}, [("get_data_capabilities", {})])
    cell = parse_cell(q)
    live = any(word in q for word in ("当前", "现在", "实时"))
    when = dates[0] if dates else (current_frame if live else previous.get("time"))
    if cell is not None and (isinstance(cell, str) or not 0 <= cell <= MAX_CELL_ID):
        # Never substitute a previous cell, a line or the entire domain for invalid input.
        return Plan({}, [("query_grid_probability", {"time": when, "cell_id": cell})])
    intent = previous.get("intent", "")
    if "报告" in q:
        intent = "report"
    elif re.search(r"措施|规程|建议|接地|避雷器", q):
        intent = "measures"
    elif re.search(r"排行|排名|哪些线路|重点值守", q):
        intent = "rank"
    elif "联合" in q or ("落雷" in q and re.search("风险|研判|概率", q)):
        intent = "joint"
    elif cell is not None or re.search("格点|概率|网格", q):
        intent = "grid"
    elif re.search(r"风险|研判", q):
        intent = "line"
    elif re.search(r"落雷|实况|历史", q) or live:
        intent = "lightning"
    elif not (dates or line):
        return Plan({}, [], "请说明要查询的落雷、格点、线路、措施或报告。")
    if not intent:
        intent = "line" if line else ""
    if not dates and re.search(r"\d{4}[-/]\d|\d{1,2}:\d", q):
        return Plan({}, [], "时间不完整，请补充日期和时分，例如 2026-06-01 08:00。")
    if "全域" in q and not line:
        line_id = None
    if live and not dates and not current_frame:
        return Plan({}, [], "没有可用的当前回放帧，请先开始回放或提供明确时间。")
    context = {"intent": intent, "line_id": line_id, "time": when}
    if not intent:
        return Plan(context, [], "请说明要查询的内容。")
    if intent == "measures":
        key = next((x for x in ("接地", "避雷器", "绝缘", "巡视") if x in q), None)
        return Plan(context, [("search_measures", {"line_id": line_id, "query": key})])
    if intent in ("line", "joint") and not line_id:
        return Plan(context, [], "请提供线路编号，例如 MOCK-LINE-001。")
    if not when:
        if cell is not None:
            context["cell_id"] = cell
        return Plan(context, [], "请补充起报时刻，例如 2026-06-01 08:00（北京时间）。")
    if intent == "grid":
        grid_id = cell
        if grid_id is None and not line and "全域" not in q:
            grid_id = previous.get("cell_id")
        context["cell_id"] = grid_id
        if grid_id is not None:
            context["line_id"] = None
        steps = [
            (
                "query_grid_probability",
                {"time": when, "cell_id": grid_id, "line_id": context["line_id"]},
            )
        ]
    elif intent == "line":
        steps = [("assess_line_risk", {"time": when, "line_id": line_id})]
    elif intent == "rank":
        steps = [("rank_risk_lines", {"time": when})]
    elif intent == "joint":
        try:
            dt = align(parse_time(when))
            start = (dt - timedelta(hours=1)).isoformat()
            end = dt.isoformat()
        except (ToolInputError, OverflowError):
            start = end = when
        steps = [
            ("query_lightning", {"start_time": start, "end_time": end, "line_id": line_id}),
            ("assess_line_risk", {"time": when, "line_id": line_id}),
            ("query_grid_probability", {"time": when, "line_id": line_id}),
        ]
    elif intent == "report":
        steps = [("get_data_capabilities", {}), ("build_report", {"time": when})]
    else:
        end = dates[1] if len(dates) > 1 else None
        short = re.search(r"(?:至|到|~)\s*(\d{1,2}:\d{2})", q)
        if short and not end:
            end = when[:10] + " " + short[1]
        if (live or "本帧" in q) and not end:
            try:
                end = (align(parse_time(when)) + STEP).isoformat()
            except (ToolInputError, OverflowError):
                end = when
        args = {"start_time": when, "end_time": end}
        steps = [("query_lightning", dict(args, line_id=line_id))]
        if "全域" in q and line:
            steps.insert(0, ("query_lightning", args))
    return Plan(context, steps)


class RulePlanner:
    """Review each observation before allowing the next tool to run."""

    def chat(self, state):
        plan = state["plan"]
        observations = [x["result"] for x in state["trace"]]
        if plan.prompt:
            return AIMessage(content=plan.prompt)
        if observations and not observations[-1]["ok"]:
            return AIMessage(content=observations[-1]["error"])
        if len(observations) < len(plan.steps):
            tool, args = plan.steps[len(observations)]
            return AIMessage(
                content="", tool_calls=[{"name": tool, "args": args, "id": uuid4().hex}]
            )
        if plan.refuse:
            return AIMessage(content=plan.refuse)
        if observations and observations[-1]["tool"] == "build_report":
            return AIMessage(content=observations[-1]["data"]["markdown"])
        notes = dict.fromkeys(n for obs in observations for n in obs["caveats"] if n != LIMIT)
        return AIMessage(content="\n".join([x["summary"] for x in observations] + list(notes)))
