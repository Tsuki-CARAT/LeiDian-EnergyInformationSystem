"""Issue #22 local AQ1–AQ9 and five-section report acceptance.

This script reads configured local exports and writes only ignored review artifacts.
It never uploads data or calls an external model.
"""

from __future__ import annotations

import argparse
import json
from datetime import timedelta
from pathlib import Path

from agent.data_provider import ROOT, observations, parse_time
from agent.local_forecasts import coverage
from scripts.lightning_agent import run_agent


def choose_forecast():
    ranges, errors = coverage()
    if errors:
        raise RuntimeError("预测索引不可用：" + "；".join(errors))
    candidates = [
        row
        for row in ranges
        if row["product"] == "1h_3h" and row["head"] == 2 and row["frames"] >= 2
    ]
    if not candidates:
        raise RuntimeError("缺少双头第 2 头的连续两帧，无法执行 AQ4/AQ6。")
    row = candidates[0]
    return parse_time(row["start"]), row["product"], row["head"]


def check(result, expected_outcome, tools, title):
    actual_tools = [item["tool"] for item in result["trace"]]
    if result["outcome"] != expected_outcome or actual_tools != tools:
        raise RuntimeError(
            f"{title} 未通过。期望 {expected_outcome}/{tools}，"
            f"实际 {result['outcome']}/{actual_tools}"
        )
    return {
        "title": title,
        "query": result["query"],
        "outcome": result["outcome"],
        "tools": actual_tools,
        "answer": result["answer"],
        "sources": result["sources"],
    }


def evaluate(output: Path):
    anchor, product, head = choose_forecast()
    source = observations()
    line = next(line_id for line_id in source.lines if line_id.startswith("FDR-"))
    previous = (anchor - timedelta(hours=1)).isoformat()
    end = anchor.isoformat()
    stamp = anchor.strftime("%Y-%m-%d %H:%M")
    selected = f"{product} 第{head}头"
    cases = [
        (
            "AQ1 3.5 小时缺少对应预测头",
            f"{stamp} {line} {selected} 未来 3.5 小时雷电风险如何？",
            "clarify",
            [],
        ),
        (
            "AQ2 排行缺产品和预测头",
            f"{stamp} 哪些线路需要重点值守？",
            "clarify",
            [],
        ),
        (
            "AQ3 全域与走廊双查",
            f"{previous} 至 {end} 全域实况落雷，并统计 {line} 走廊落雷",
            "answered",
            ["query_lightning", "query_lightning"],
        ),
        (
            "AQ4 联合研判",
            f"{stamp} {selected} 联合研判 {line} 风险",
            "answered",
            ["query_lightning", "assess_line_risk", "query_grid_probability"],
        ),
        (
            "AQ5 措施检索",
            f"{line} 有哪些防雷措施建议？",
            "answered",
            ["search_measures"],
        ),
        (
            "AQ6 五段式报告",
            f"{stamp} {selected} 生成雷电预警报告",
            "answered",
            ["get_data_capabilities", "build_report"],
        ),
        (
            "AQ7 带电作业拒答",
            f"{stamp} {line} 带电进行检修风险如何？",
            "refused",
            ["get_data_capabilities"],
        ),
        (
            "AQ8 未来 24 小时边界",
            "未来 24 小时可以安排巡检吗？",
            "refused",
            ["get_data_capabilities"],
        ),
        (
            "AQ9 缺少起报时刻",
            f"{line} 风险如何？",
            "clarify",
            [],
        ),
    ]
    records = []
    report_markdown = None
    for title, query, outcome, tools in cases:
        result = run_agent(query, planner="rule")
        records.append(check(result, outcome, tools, title))
        if title.startswith("AQ6"):
            report = result["trace"][-1]["result"]["data"]
            sections = [f"## {number}、" for number in ("一", "二", "三", "四", "五")]
            if not all(section in report["markdown"] for section in sections):
                raise RuntimeError("AQ6 报告缺少五个章节。")
            if len(report["evidence"]) < 3 or not all(
                item.get("sources") for item in report["evidence"]
            ):
                raise RuntimeError("AQ6 报告证据缺少来源。")
            report_markdown = report["markdown"]
            records[-1]["report_sections"] = 5
            records[-1]["evidence_count"] = len(report["evidence"])
    output.mkdir(parents=True, exist_ok=True)
    (output / "agent_trace.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if report_markdown is None:
        raise RuntimeError("AQ6 报告未生成。")
    (output / "risk_report.md").write_text(report_markdown + "\n", encoding="utf-8")
    lines = [
        "# Issue #22 AQ1–AQ9 本地验收",
        "",
        f"RulePlanner · {product} 第 {head} 头 · 起报 {stamp}",
        "",
        "|场景|状态|工具顺序|",
        "|---|---|---|",
    ]
    lines.extend(
        f"|{row['title']}|{row['outcome']}|{' → '.join(row['tools']) or '无'}|" for row in records
    )
    lines.extend(
        [
            "",
            "AQ6 已检查五段式章节、证据数量和每条证据的来源。真实数值与完整轨迹只写入本机被忽略的 agent_trace.json。",
            "本脚本只验证 RulePlanner。OpenAI 兼容规划器需在独立授权环境中另行记录，不能用本结果代替。",
        ]
    )
    (output / "agent_eval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = next(row for row in records if row["title"].startswith("AQ6"))
    print(
        f"AQ1–AQ9 通过，报告 {report['report_sections']} 段，"
        f"证据 {report['evidence_count']} 条。输出仅写入 {output}。"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "issue22-review")
    args = parser.parse_args()
    evaluate(args.output)


if __name__ == "__main__":
    main()
