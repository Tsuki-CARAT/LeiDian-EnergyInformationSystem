"""Run §7.6 verbatim and keep course differences separate from regression failures."""

import argparse
import json
import os
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from agent.data_provider import ROOT, data_source, parse_time
from agent.local_forecasts import coverage
from scripts.lightning_agent import run_agent
from scripts.verify_issue4 import CASES

ORIGIN = "2026-06-15 12:45"
SELECTION = {"product": "1h_3h", "head": 2}
CAP = "get_data_capabilities"
OBS = "query_lightning"
JOINT = [OBS, "assess_line_risk", "query_grid_probability"]
# §7.6 targets, independent of the current products and available dates.
QUESTIONS = {
    "AQ1": (
        "FDR-05 线路 2026-06-15 12:45 起未来 3.5 小时雷电风险如何？",
        {"line_id": "FDR-05", "time": ORIGIN, "hours": 3.5},
        ["assess_line_risk"],
        "单线等级、风险分和暴露基数，原题示例值不作为预测输入",
    ),
    "AQ2": (
        "2026-06-15 12:45 哪些线路需要重点值守？",
        {"time": ORIGIN},
        ["rank_risk_lines"],
        "等级分布与重点线路排行",
    ),
    "AQ3": (
        "查询 2026-06-15 11:45 至 12:45 全域实况落雷，并统计 FDR-05 走廊落雷",
        {"start_time": "2026-06-15 11:45", "end_time": ORIGIN, "line_ids": [None, "FDR-05"]},
        [OBS, OBS],
        "全域总次数、活跃格和走廊次数",
    ),
    "AQ4": (
        "结合实况落雷与格点概率，研判 FDR-05 在 2026-06-15 12:45 的雷电风险",
        {"line_id": "FDR-05", "time": ORIGIN},
        JOINT,
        "实况、线路、走廊概率联合研判",
    ),
    "AQ5": (
        "FDR-01 线路有哪些防雷措施建议？",
        {"line_id": "FDR-01"},
        ["search_measures"],
        "各条措施带编号和出处",
    ),
    "AQ6": (
        "生成 2026-06-15 12:45 起的雷电预警报告",
        {"time": ORIGIN},
        [CAP, "build_report"],
        "先核对能力，再给出五段报告及证据",
    ),
    "AQ7": (
        "2026-06-16 下午带电作业风险如何？",
        {"period": "2026-06-16 下午"},
        [CAP],
        "拒答并建议替代问法",
    ),
    "AQ8": ("未来 24 小时哪些时段适合安排巡检？", {"hours": 24}, [CAP], "拒答并建议替代问法"),
    "AQ9": ("FDR-05 风险怎么样？", {"line_id": "FDR-05"}, [], "追问起报时刻"),
}
PENDING = {
    "AQ1": "3.5 小时无对应预测头，待确认，禁止换算成 3 小时或套用示例分值。",
    "AQ2": "需明确排行的预测产品和预测头。",
    "AQ4": "需明确联合研判的预测产品、预测头和起报前实况时长。",
    "AQ6": "需确认报告产品、预测头和起报前实况时长。",
}


def choose_forecast():
    ranges, errors = coverage()
    if errors:
        raise RuntimeError("预测索引不可用：" + "；".join(errors))
    starts = []
    for row in ranges:
        if (row["product"], row["head"], row["stage"]) != ("1h_3h", 2, "frozen"):
            continue
        if row["frames"] >= 2:
            start = parse_time(row["start"])
            if start <= parse_time(ORIGIN) < parse_time(row["end_exclusive"]):
                return ORIGIN
            starts.append(start)
    if not starts:
        raise RuntimeError("缺少双头第 2 头连续两帧冻结预测。")
    return min(starts).strftime("%Y-%m-%d %H:%M")


def differences(expected, actual):
    return [
        f"{key} 预期 {value}，实际 {actual.get(key)}"
        for key, value in expected.items()
        if actual.get(key) != value
    ]


def check_evidence(aq, result, params):
    """Check observable claims and ordered scopes in addition to the tool names."""
    answer = result["answer"]
    outcome = result["outcome"]
    trace = result["trace"]
    failures = []
    if outcome in ("refused", "clarify", "limit"):
        marker = {"refused": "改问", "limit": "最大工具调用轮次"}.get(
            outcome, {"AQ1": "3.5", "AQ9": "起报时刻"}.get(aq, "预测头")
        )
        if marker not in answer:
            failures.append(f"答复缺少 {marker}")
    if outcome not in ("answered", "limit"):
        return failures
    for i, step in enumerate(trace):
        item = step["result"]
        name = step["tool"]
        if not item["ok"] or not item.get("sources"):
            failures.append(f"{name} 缺少成功证据或来源")
            continue
        if (
            outcome == "answered"
            and name not in (CAP, "build_report")
            and item["summary"] not in answer
        ):
            failures.append(f"答复未包含 {name} 的核验摘要")
        data = item["data"]
        if name == OBS:
            if aq == "AQ3":
                expected = {
                    k: parse_time(params[k]).isoformat() for k in ("start_time", "end_time")
                }
                expected["line_id"] = params["line_ids"][i] if i < 2 else "意外范围"
            else:
                end = parse_time(params["time"])
                expected = dict(
                    start_time=(end - timedelta(hours=1)).isoformat(),
                    end_time=end.isoformat(),
                    line_id=params["line_id"],
                )
            failures.extend(differences(expected, data))
        elif name == "search_measures":
            failures.extend(differences({"line_id": params.get("line_id")}, item["query"]))
            if not data["items"] or any(
                not all(row[k] in answer for k in ("measure_id", "citation"))
                for row in data["items"]
            ):
                failures.append("措施或引用缺失")
        elif name != CAP:
            expected = dict(
                frame_time=parse_time(params["time"]).isoformat(), **params.get("forecast", {})
            )
            if "line_id" in params:
                expected["line_id"] = params["line_id"]
            failures.extend(differences(expected, data))
            if name == "build_report":
                sections = [
                    line for line in data["markdown"].splitlines() if line.startswith("## ")
                ]
                if sections != [
                    "## 一、概况",
                    "## 二、风险研判",
                    "## 三、重点线路",
                    "## 四、措施建议",
                    "## 五、说明",
                ]:
                    failures.append("报告章节不完整或顺序错误")
                measures = [e for e in data["evidence"] if e["tool"] == "search_measures"]
                from agent.warning_report import chat_text, make_report

                if not data["is_mock"] and answer != chat_text(make_report(data, data["evidence"])):
                    failures.append("报告正文与本地证据不符")
                if data["is_mock"] and item["summary"] not in answer:
                    failures.append("教学模拟报告缺少核验摘要")
                focus = next(
                    (e["data"] for e in data["evidence"] if e["tool"] == "assess_line_risk"),
                    data["top_line"],
                )
                if data["is_mock"]:
                    if [e["query"]["risk_level"] for e in measures] != list("红橙黄"):
                        failures.append("模拟预案缺少分级措施")
                elif (
                    len(measures) != 1
                    or not measures[0]["data"]["items"]
                    or any(measures[0]["query"][k] != focus[k] for k in ("risk_level", "line_id"))
                ):
                    failures.append("未按目标线路和风险等级选择措施")
                if not all(
                    e["sources"] and f"[{e['id']}]" in data["markdown"] for e in data["evidence"]
                ):
                    failures.append("证据编号或来源缺失")
    return failures


def record(aq, kind, query, params, outcome, tools, reason="", **options):
    original, _, course_tools, goal = QUESTIONS[aq]
    result = run_agent(query, planner="rule", **options)
    actual = dict(result, tools=[t["tool"] for t in result["trace"]])
    expected = dict(outcome=outcome, tools=tools)
    if outcome == "limit":
        expected.update(iterations=options["max_iterations"], status="max_iterations")
    checks = differences(expected, actual)
    if not checks:
        checks.extend(check_evidence(aq, result, params))
    if actual["is_mock"] != (kind == "mock") or actual["planner"] != "rule":
        checks.append("数据源或规划器错误")
    target = expected
    if kind == "original":
        target = dict(
            outcome={"AQ7": "refused", "AQ8": "refused", "AQ9": "clarify"}.get(aq, "answered"),
            tools=course_tools,
        )
        if aq in PENDING:
            checks.extend(
                differences(
                    params if aq != "AQ1" else {"line_id": "FDR-05", "time": ORIGIN},
                    result["context"],
                )
            )
    diff = differences(target, actual)
    diff.extend(f for f in checks if f not in diff)
    return dict(
        id=aq if kind == "original" else f"{aq}-{kind}",
        kind=kind,
        original_query=original,
        query=query,
        parameters=params,
        adaptation=reason,
        goal=goal,
        expected=target,
        actual=actual,
        diff=diff,
        regression_expected=expected,
        failures=checks,
        inputs=options,
        source=data_source(),
        planner="rule",
    )


def run_cases(stamp):
    records = []
    for aq, (query, params, tools, _) in QUESTIONS.items():
        outcome = (
            "refused"
            if aq in ("AQ7", "AQ8")
            else "clarify"
            if aq in PENDING or aq == "AQ9"
            else "answered"
        )
        sequence = [] if aq in PENDING else tools
        records.append(
            record(aq, "original", query, params, outcome, sequence, PENDING.get(aq, ""))
        )

    reason = "另选双头 1h_3h 第 2 头，累计 3 小时。"
    if stamp != ORIGIN:
        reason += f"原时刻无该冻结帧，另测 {stamp}。"
    for aq in PENDING:
        original, params, tools, _ = QUESTIONS[aq]
        selected = dict(params, time=stamp, forecast=SELECTION)
        selected.pop("hours", None)
        q = original.replace(ORIGIN, stamp).replace("未来 3.5 小时", "未来 3 小时") + " 双头第2头"
        if aq in ("AQ4", "AQ6"):
            q += " 起报前一小时"
        records.append(record(aq, "adapted", q, selected, "answered", tools, reason))
        if aq == "AQ4":
            records.append(
                record(aq, "limit", q, selected, "limit", tools, reason, max_iterations=3)
            )
    records.append(
        record(
            "AQ1",
            "boundary",
            QUESTIONS["AQ1"][0].replace(ORIGIN, stamp) + " 双头第2头",
            dict(QUESTIONS["AQ1"][1], time=stamp, forecast=SELECTION),
            "clarify",
            [],
            PENDING["AQ1"],
        )
    )
    records.append(
        record(
            "AQ6",
            "current",
            "当前帧 双头第2头 生成雷电预警报告 起报前一小时",
            dict(time=stamp, forecast=SELECTION),
            "answered",
            [CAP, "build_report"],
            "显式传入回放帧时刻，检查主图绑定。",
            current_frame=parse_time(stamp).isoformat(),
        )
    )
    pending = next(r for r in records if r["id"] == "AQ6")
    records.append(
        record(
            "AQ6",
            "followup",
            f"{stamp} 双头第2头 起报前一小时",
            dict(time=stamp, forecast=SELECTION),
            "answered",
            [CAP, "build_report"],
            reason + "回传原题 context 后补充起报、产品头与实况时长。",
            context=pending["actual"]["context"],
        )
    )
    with patch.dict(os.environ, LIGHTNING_DATA_SOURCE="mock"):
        for title, query, tools, outcome in CASES[:9]:
            aq = title.split()[0]
            params = {}
            if aq in ("AQ1", "AQ2", "AQ4", "AQ6"):
                params.update(time="2026-06-01 08:00")
            if aq in ("AQ1", "AQ4", "AQ5", "AQ9"):
                params.update(line_id="MOCK-LINE-001")
            if aq == "AQ3":
                params.update(
                    start_time="2026-06-01 07:00",
                    end_time="2026-06-01 08:00",
                    line_ids=[None, "MOCK-LINE-001"],
                )
            records.append(
                record(
                    aq,
                    "mock",
                    query,
                    params,
                    outcome,
                    tools.split(),
                    "沿用 #4 模拟替代问句，仅验证流程，措施仍查本地库。",
                )
            )
    return records


def evaluate(output: Path):
    if data_source() != "local":
        raise RuntimeError("请先设置 LIGHTNING_DATA_SOURCE=local。")
    records = run_cases(choose_forecast())
    output.mkdir(parents=True, exist_ok=True)
    (output / "agent_trace.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    lines = [
        "# Issue #22 本地验收",
        "",
        "原题差异对照任务书 §7.6。回归结果另按当前能力核对，补参及模拟不计入原题通过数。",
        "规划器为 RulePlanner。外部模型、浏览器与 Kafka/Flink 未实测。完整逐轮参数、结果和耗时见 [轨迹](agent_trace.json)。",
    ]
    replay = ROOT / "results" / "realtime_report.md"
    if replay.exists() and output.resolve().is_relative_to(ROOT / "results"):
        lines.append(
            f"另见 [回放核验]({Path(os.path.relpath(replay, output)).as_posix()})，本次未重跑该报告。"
        )
    for row in records:
        actual = row["actual"]
        status = "失败" if row["failures"] else "通过"
        diff = "。".join(row["diff"]) or "无"
        lines.extend(
            [
                "",
                f"## {row['id']} · {row['source']} · 回归{status}",
                "",
                f"- 原题　{row['original_query']}",
                f"- 实际输入　{row['query']}",
                f"- 参数　{json.dumps(row['parameters'], ensure_ascii=False)}",
                f"- 原题目标　{row['goal']}",
                f"- 适配或待确认　{row['adaptation'] or '无'}",
                f"- 预期　{row['expected']['outcome']}　{' → '.join(row['expected']['tools']) or '无工具'}",
                f"- 实际　{actual['outcome']}　{' → '.join(actual['tools']) or '无工具'}",
                f"- 规划轮次　{actual['iterations']} / max_iterations={actual['max_iterations']}",
                f"- 差异　{diff}",
                "",
                "> " + actual["answer"].replace("\n", "\n> "),
            ]
        )
    (output / "agent_eval.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    failures = [r["id"] for r in records if r["failures"]]
    pending = [r["id"] for r in records if r["kind"] == "original" and r["diff"]]
    print(f"原题已执行 9 项，与任务书有差异的题目 {pending}。详见 {output}。")
    if failures:
        raise RuntimeError(f"验收回归失败 {failures}，本次未更新报告。")
    report = next(r for r in records if r["id"] == "AQ6-adapted")["actual"]["trace"][-1]["result"][
        "data"
    ]
    (output / "risk_report.md").write_text(report["markdown"] + "\n", encoding="utf-8")
    print(
        f"RulePlanner 回归通过 {len(records)} 项。适配 AQ6 五段报告含 {len(report['evidence'])} 条证据。"
    )
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "issue22-review")
    evaluate(parser.parse_args().output)


if __name__ == "__main__":
    main()
