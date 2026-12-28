"""Reproducible 10 kV measure selection shared by retrieval and evidence checks."""

import csv
import re

from agent import decision
from agent.data_provider import DataError, ToolInputError, data_dir, data_source

MEASURES = ["measures_library.csv", "regulations_index.csv"]
# Retain the synthetic classroom exercise. Local reports never use this mapping.
MOCK_PRIORITIES = {"红": 1, "橙": 2, "黄": 3}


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


def select_measures(query=None, risk_level=None, top_k=3, line_id=None, as_of=None, forecast=None,lookback_minutes=None):
    measures, regs = library()
    if forecast and not (as_of and line_id):
        raise ToolInputError("请指定线路和起报时刻。")
    p, files = decision.profile(line_id, as_of, forecast,lookback_minutes) if line_id else ({}, [])
    local = data_source() == "local"
    if p.get("prediction"):
        risk_level = p["prediction"]["risk_level"]
    voltage = f"{p.get('kv', 10):g}kV"
    selected = []
    for row in measures:
        if voltage not in row["applicable_voltage"].split("/"):
            continue
        if query and not any(
            query.casefold() in row[key].casefold()
            for key in ("measure_id", "category", "measure_text", "citation")
        ):
            continue
        cite = row["citation"]
        priority = int(row["priority"])
        if not local and risk_level in MOCK_PRIORITIES and priority != MOCK_PRIORITIES[risk_level]:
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
    if not local:
        items = sorted(selected, key=lambda row: (row["priority"], row["measure_id"]))[:top_k]
        summary = "\n".join(
            f"{r['measure_id']} {r['measure_text']}〔{r['citation']}〕"
            f"（适用 {r['applicable_voltage']}，priority={r['priority']}，reg_ids={','.join(r['reg_ids']) or '无明确索引匹配'}）"
            for r in items
        )
        return dict(items=items), summary or "未检索到匹配措施。", MEASURES
    items = decision.annotate(selected, p, risk_level,query)[:top_k]
    keys = [r["card"] for r in items if r["card"]]
    if query:
        keys += [
            k
            for k, v in decision.CARDS.items()
            if query in (v["keywords"] + v["summary"]) or query.upper() == k
        ]
    else:
        keys += ["K1", "K2", "K3"]
    cards = decision.references(keys)
    sources = list(
        dict.fromkeys(
            MEASURES
            + files
            + (
                ["knowledge/index.json"]
                + [s for c in cards.values() if c["pdf"] for s in c["sources"]]
                if cards
                else []
            )
        )
    )
    rows = []
    for item in items:
        key = item["card"]
        ref = f"[{key}]" if key in cards else ""
        ids = "、".join(item["reg_ids"])
        cite = item["citation"] + (f"（{ids}，索引）" if ids else "")
        rows.append(
            f"**{item['phase']} · {item['measure_id']}**　{item['why']}{ref}  \n"
            f"备选措施　{item['measure_text']}  \n"
            f"出处　{cite} · {item['applicable_voltage']} · 库内优先级 {item['priority']}"
        )
    if not rows:
        rows.append(
            "以下为匹配的参考条款，未匹配到可直接引用的措施条目。"
            if cards
            else "未检索到匹配措施。"
        )
    if not decision.CARDS:
        rows.append("扩展条款索引不可用，本次仅使用原始措施库。")
    if cards and query:
        extra = [
            f"- {decision.CARDS[k]['summary']}[{k}]"
            for k in cards
            if k not in {r["card"] for r in items}
        ]
        if extra:
            rows.append("**条款与适用范围**\n\n" + "\n".join(extra[:4]))
    summary = "\n\n".join(filter(None, [decision.describe(p), *rows]))
    return dict(items=items, profile=p, cards=cards), summary, sources
