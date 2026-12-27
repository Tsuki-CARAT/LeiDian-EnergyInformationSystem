"""Reproducible 10 kV measure selection shared by retrieval and evidence checks."""

import csv
import re

from agent.data_provider import DataError, data_dir

MEASURES = ["measures_library.csv", "regulations_index.csv"]
# Project policy, not a regulatory assignment of alert levels.
REPORT_PRIORITIES = {"红": 1, "橙": 2, "黄": 3}


def library():
    location = data_dir()
    tables = []
    for filename, keys in zip(
        MEASURES,
        [
            {
                "measure_id",
                "category",
                "citation",
                "priority",
                "applicable_voltage",
                "measure_text",
            },
            {"reg_id", "code", "title"},
        ],
    ):
        try:
            with (location / filename).open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            if not rows or not all(all((row.get(k) or "").strip() for k in keys) for row in rows):
                raise ValueError()
            if filename == MEASURES[0] and any(
                row["priority"] not in {"1", "2", "3"} for row in rows
            ):
                raise DataError("措施库优先级无效，应为 1、2 或 3。")
            tables.append(rows)
        except (OSError, ValueError, csv.Error):
            raise DataError(f"措施库数据不可用，请检查 {filename}。") from None
    return tables


def select_measures(query=None, risk_level=None, top_k=3):
    measures, regs = library()
    selected = []
    for row in measures:
        if "10kV" not in row["applicable_voltage"].split("/"):
            continue
        if query and not any(
            query.casefold() in row[key].casefold()
            for key in ("measure_id", "category", "measure_text", "citation")
        ):
            continue
        cite = row["citation"]
        priority = int(row["priority"])
        if risk_level in REPORT_PRIORITIES and priority != REPORT_PRIORITIES[risk_level]:
            continue
        refs = [
            r["reg_id"]
            for r in regs
            if re.search(r"(?<![A-Za-z0-9.-])" + re.escape(r["code"]) + r"(?![A-Za-z0-9.-])", cite)
            or r["title"] == cite
            or f"《{r['title']}》" in cite
        ]
        selected.append(
            dict(
                measure_id=row["measure_id"],
                measure_text=row["measure_text"],
                citation=cite,
                applicable_voltage=row["applicable_voltage"],
                priority=priority,
                reg_ids=refs,
            )
        )
    items = sorted(selected, key=lambda x: (x["priority"], x["measure_id"]))[:top_k]
    summary = "\n".join(
        f"{r['measure_id']} {r['measure_text']}〔{r['citation']}〕"
        f"（适用 {r['applicable_voltage']}，priority={r['priority']}，reg_ids={','.join(r['reg_ids']) or '无明确索引匹配'}）"
        for r in items
    )
    return (
        {"items": items},
        summary or "未检索到匹配措施。",
        MEASURES,
    )
