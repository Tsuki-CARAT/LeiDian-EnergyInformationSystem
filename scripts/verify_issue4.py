"""Reproduce the first-round agent and SSE acceptance checks with no external server."""

import json
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path

from fastapi.testclient import TestClient

from agent.data_provider import ROOT, SAMPLE, read_json
from realtime.replay_gateway import app
from scripts.lightning_agent import MODE
from scripts.lightning_agent import run_agent as run

run_agent = partial(run, planner="rule")

T = "2026-06-01 08:00"
LINE = "MOCK-LINE-001"
JOINT = f"{T} 联合研判 起报前一小时 {LINE} 风险"
CASES = [
    ("AQ1 单线", f"{T} {LINE} 线路风险", "assess_line_risk", "answered"),
    ("AQ2 排行", f"{T} 哪些线路需要重点值守", "rank_risk_lines", "answered"),
    (
        "AQ3 双范围",
        f"查询 2026-06-01 07:00 至 08:00 全域落雷及 {LINE} 走廊落雷",
        "query_lightning query_lightning",
        "answered",
    ),
    ("AQ4 联合研判", JOINT, "query_lightning assess_line_risk query_grid_probability", "answered"),
    ("AQ5 措施", f"{LINE} 有哪些防雷措施", "search_measures", "answered"),
    (
        "AQ6 报告",
        f"{T} 生成预警报告 起报前一小时",
        "get_data_capabilities build_report",
        "answered",
    ),
    ("AQ7 带电作业", "明天带电作业安全吗", "get_data_capabilities", "refused"),
    ("AQ8 巡检", "未来 24 小时可以安排巡检吗", "get_data_capabilities", "refused"),
    ("AQ9 缺时间", f"{LINE} 风险如何", "", "clarify"),
    ("超出预报能力", f"{T} {LINE} 未来 3.5 小时的风险", "get_data_capabilities", "refused"),
    ("未知线路", f"{T} FDR-99 风险", "assess_line_risk", "error"),
    ("时间越界", "2026-06-02 00:00 格点概率", "query_grid_probability", "error"),
    ("格点越界", f"{T} 格点 4615 概率", "query_grid_probability", "error"),
]


def write_json(file: Path, obj):
    file.write_text(
        json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def evaluate(directory: Path):
    records = []
    rows = []

    def check(title, result, tools, outcome):
        actual = " ".join(t["tool"] for t in result["trace"])
        if actual != tools or result["outcome"] != outcome:
            raise RuntimeError(f"{title} 未通过，工具序列 {actual}，状态 {result['outcome']}")
        records.append(result)
        rows.append(f"|{title}|{result['query']}|{actual.replace(' ', ' → ') or '无'}|{outcome}|")

    available = "本地措施检索" in run_agent("能力")["trace"][0]["result"]["data"]["supported"]
    for title, q, tools, outcome in CASES:
        result = run_agent(q)
        if "AQ5" in title and not available:
            if "不可用" not in result["answer"]:
                raise RuntimeError("未提示知识库缺失")
            title += "（仅验证降级）"
            outcome = "error"
        check(title, result, tools, outcome)
        if "AQ6" in title:
            report = result["trace"][-1]["result"]["data"]["markdown"]
            if report.count("## ") != 5:
                raise RuntimeError("报告章节不完整")
            (directory / "risk_report.md").write_text(report + "\n", encoding="utf-8")
        if "AQ9" in title:
            check(
                "补充时间", run_agent(T, context=result["context"]), "assess_line_risk", "answered"
            )

    check("循环上限 3", run_agent(JOINT, max_iterations=3), CASES[3][2], "limit")
    write_json(directory / "agent_trace.json", records)
    text = "\n".join(
        [
            "# Issue #4 模拟问句验证",
            "",
            MODE,
            "",
            "本表验证模拟问句的工具序列和结束状态。原题时间和线路替换为本地模拟范围。AQ1 的 3.5 小时另做拒答验证，未复现真实风险分。",
            "",
            "|场景|实际输入|工具顺序|实际状态|",
            "|---|---|---|---|",
            *rows,
            "",
            "answered 为正常答复，clarify 为追问，refused 为边界拒答，error 为结构化错误，limit 为达到轮次限制。",
            "完整工具参数、结果、来源、耗时与最终答复保存在同目录 agent_trace.json。",
        ]
    )
    (directory / "agent_eval.md").write_text(text + "\n", encoding="utf-8")
    print(f"问句与边界验证通过 {len(records)} 项。措施库可用：{available}")


def verify_sse(directory: Path):
    with TestClient(app) as client:
        response = client.get("/api/replay?start=94&speed=4&loop=0")
    lines = response.text.splitlines()
    if [x for x in lines if x.startswith("event:")] != [
        "event: frame",
        "event: frame",
        "event: end",
    ]:
        raise RuntimeError("SSE 事件序列异常")
    items = [json.loads(x[6:]) for x in lines if x.startswith("data: ")]
    if len(items) != 3 or items[-1]["status"] != "ended":
        raise RuntimeError("结束事件异常")
    for i, row in enumerate(items[:2]):
        if (
            row["frame_index"] != 94 + i
            or row["frame_time"] != row["frame"]["frame_time"]
            or not row["is_mock"]
        ):
            raise RuntimeError("帧标识错误")
        if row["frame"]["probability_grid"] != read_json(ROOT / SAMPLE)["probability_grid"]:
            raise RuntimeError("帧内容不一致")
    a, b = [datetime.fromisoformat(x["frame_time"].replace("Z", "+00:00")) for x in items[:2]]
    if b - a != timedelta(minutes=15):
        raise RuntimeError("事件帧不连续")
    write_json(directory / "sse_sample.json", items)
    (directory / "realtime_report.md").write_text(
        f"# Issue #4 历史回放验证\n\n使用 FastAPI TestClient 连接 /api/replay?start=94&speed=4&loop=0。"
        f"接收到两帧及 end 事件，帧时间依次为 {a.isoformat()} 和 {b.isoformat()}，相隔 15 分钟。"
        "推送时间另存于 replay_ts。完整示例保存在 sse_sample.json。\n\n"
        "只验证本地模拟历史回放。复用单帧空间场，不含实况在线链路、真实预测及 Kafka/Flink 验证。\n",
        encoding="utf-8",
    )
    print("回放验证通过，收到两帧及结束事件。")


if __name__ == "__main__":
    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    evaluate(out)
    verify_sse(out)
