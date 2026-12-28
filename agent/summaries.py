"""Render claims from structured tool fields. The verifier repeats this at the trust boundary."""

from agent.data_provider import data_source, observations, parse_time, provider, usage_note
from agent.durations import duration_label

RISK_NOTE = "按额外合成杆塔表逐塔聚合，风险分不是跳闸概率。"
LOCAL_RISK_NOTE = "按全部杆塔所在格的原始概率聚合，风险分不是跳闸概率。"
PRODUCT_NOTE = "共享帧未指定预测头，不能推断具体预报时段。"


def forecast_note(meta):
    if meta.get("is_mock") is False:
        stage = "验证预览" if meta["stage"] == "validation" else "冻结版本"
        return (
            f"{stage} · {meta['product']} 第 {meta['head']} 头（{meta['window_kind']}），"
            f"北京时间有效窗口 [{meta['valid_start']}, {meta['valid_end']})。"
            f"模型 {meta['model_version']}，校准 {meta['calibration_version']}（{meta['calibration_source']}），"
            f"模型阈值 {meta['threshold']}（{meta['threshold_source']}）。"
        )
    if meta.get("head") is None:
        return PRODUCT_NOTE
    return (
        f"独立合成测试场 {meta['product']} 第 {meta['head']} 头，"
        f"有效窗口 [{meta['valid_start']}, {meta['valid_end']})，仅验证流程。"
    )


def report_risk_note(meta):
    return LOCAL_RISK_NOTE if meta.get("is_mock") is False else RISK_NOTE


def caveats(name, data):
    notes = [usage_note()]
    if name == "query_lightning":
        notes.append("统计包含起始时刻，不含截止时刻。走廊按杆塔所在格去重。")
        if data.get("detail"):
            notes.append("格点行列从 0 开始。")
        elif data["active_cells"] > len(data["hotspots"]):
            notes.append("格点按落雷次数从高到低排列，次数相同时按格点编号从小到大排列。")
        if data["is_mock"]:
            notes.append("样例没有雷电流，强度及极性不可用。")
    elif name == "query_grid_probability":
        notes.extend(
            [
                forecast_note(data),
                "阈值仅供演示。未提供次数与强度预测。"
                if data["is_mock"]
                else "走廊按格点去重，查询阈值仅影响格点计数。条件次数不能作为事件总数，最大绝对电流不预测极性。",
            ]
        )
    elif name in {"assess_line_risk", "rank_risk_lines"}:
        notes.extend(
            [
                RISK_NOTE
                if data["is_mock"]
                else "按全部杆塔所在格的原始概率核验，暴露阈值 0.35。风险分不是跳闸概率。",
                forecast_note(data),
            ]
        )
    elif name == "build_report":
        notes.extend([forecast_note(data), report_risk_note(data)])
    elif name == "search_measures":
        notes.append("历史记录不代表当前缺陷。库内优先级不等于施工顺序，具体方案须专业复核。")
    elif name == "get_data_capabilities":
        if data["is_mock"]:
            notes.extend([PRODUCT_NOTE, "显式选择产品和预测头时仅使用独立合成测试场。"])
        elif data["forecast_errors"]:
            notes.append("预测索引校验失败，预测、线路研判、排行和报告已停用。")
        elif data["forecast_ranges"]:
            notes.append("预测按产品、预测头和起报范围提供，区间左闭右开。")
        else:
            notes.append("当前仅接入历史观测，未接入预测和风险表。")
        notes.extend(data["forecast_errors"])
    return notes


def verdict(row):
    return (
        f"{row['line_id']} {'模拟' if row.get('is_mock', True) else ''}走廊风险{row['risk_level']}色，风险分 {row['risk_score']:.4f}，"
        f"暴露杆塔 {row['exposed_towers']}/{row['tower_count']} 基。"
    )


def hotspot_summary(data):
    """Distinguish a ranked sample from the complete set of cells with observations."""
    cells = data["hotspots"]
    if not cells:
        return ""
    shown = len(cells)
    active = data["active_cells"]
    total = data["total_strokes"]
    listing = "、".join(f"{c['cell_id']}（{c['count']} 次）" for c in cells)
    if active == shown:
        return f"全部 {active} 个活跃格点为 {listing}，合计 {total} 次。"
    if cells[0]["count"] * active == total:
        ids = "、".join(str(c["cell_id"]) for c in cells)
        return (
            f"{active} 个活跃格点各有 {cells[0]['count']} 次落雷，合计 {total} 次。"
            f"按编号列出前 {shown} 个格点 {ids}。"
        )
    subtotal = sum(c["count"] for c in cells)
    return (
        f"热点格点（按落雷次数取前 {shown} 个）为 {listing}。\n"
        f"前 {shown} 个格点共 {subtotal} 次（占 {subtotal / total:.1%}），"
        f"其余 {active - shown} 个格点共 {total - subtotal} 次，合计 {total} 次。"
    )


def lightning(data):
    start, end = (parse_time(data[key]) for key in ("start_time", "end_time"))
    if detail := data.get("detail"):
        order = {
            "peak": "按绝对电流从大到小",
            "latest": "按时间从晚到早",
            "time": "按时间从早到晚",
        }[detail["order"]]
        scope = f"{data['line_id']} 走廊" if data["line_id"] else "全域"
        title = f"{scope} · {detail['sign'] or '落雷'}明细 · {order}"
        period = f"北京时间 {start:%Y-%m-%d %H:%M:%S} 至 {end:%Y-%m-%d %H:%M:%S}"
        if not detail["items"]:
            return f"{title}\n\n{period}，没有符合条件的记录。"
        total, size, page = detail["total"], detail["size"], detail["page"]
        if detail.get("limited"):
            title += f" · 前 {size} 条" if total >= size else f" · 仅有 {total} 条"
        else:
            title += f" · 共 {total} 条"
            if total > size:
                title += f" · 第 {page}/{(total + size - 1) // size} 页"
        rows = [
            title,
            "",
            period,
            "",
            "|序号|北京时间|格点|行|列|极性|电流（kA）|",
            "|---:|---|---:|---:|---:|---|---:|",
        ]
        for i, row in enumerate(detail["items"], (page - 1) * size + 1):
            rows.append(
                f"|{i}|{row['event_time'][11:23]}|{row['cell_id']}|{row['row']}|"
                f"{row['col']}|{row['polarity']}|{row['current_ka']:+g}|"
            )
        return "\n".join(rows)
    seconds = (end - start).total_seconds()
    duration = (
        "0分钟"
        if seconds == 0
        else duration_label(int(seconds // 60))
        if seconds % 60 == 0
        else f"{seconds:g}秒"
    )
    summary = (
        f"{data['line_id'] or '全域'} 北京时间 [{start.isoformat(' ')}, {end.isoformat(' ')})，共{duration}，"
        f"{'模拟' if data['is_mock'] else '入格'}落雷 {data['total_strokes']} 次，活跃格 {data['active_cells']} 个。"
    )
    if not data["is_mock"]:
        if data.get("only_sign"):
            summary = "仅统计" + data["only_sign"] + "。" + summary
        if data.get("mean_abs_ka") is not None:
            summary += f"平均绝对电流 {data['mean_abs_ka']:.1f} kA。"
        if not seconds:
            summary += "起止相同，左闭右开区间为空。"
        elif start != parse_time(data["frame_time"]):
            summary += (
                f"首帧按 {parse_time(data['frame_time']):%H:%M} 对齐，仅计入实际区间内的事件。"
            )
        peak = data["max_current_ka"]
        summary += f"正闪 {data['positive']} 次，负闪 {data['negative']} 次。"
        summary += f"最大绝对电流 {peak:g} kA。" if peak is not None else "无落雷，无电流峰值。"
        if peak is not None and "positive_peak_ka" in data:
            summary += (
                "分极性绝对峰值为"
                + "、".join(
                    label + ("无记录" if value is None else f" {value:g} kA")
                    for label, value in (
                        ("正闪", data["positive_peak_ka"]),
                        ("负闪", data["negative_peak_ka"]),
                    )
                )
                + "。"
            )
        if data["hotspots"]:
            summary += "\n" + hotspot_summary(data)
    return summary


def grid(data):
    cell = data["cell_id"]
    scope = data["line_id"] or (f"格点 {cell}" if cell is not None else "全域")
    if not data["is_mock"]:
        parts = []
        for label, key in (("次数", "count"), ("最大绝对电流强度", "intensity")):
            value = data[key]
            parts.append(
                f"{label}预测不可用。"
                if value is None
                else f"有落雷条件下的{label}预测，格均 {value['mean']:.4g} {value['unit']}，最大 {value['maximum']:.4g} {value['unit']}。"
            )
        if cell is not None:
            row, col = divmod(cell, 71)
            return (
                f"{data['frame_time']} 格点 {cell} 的未平滑落雷概率为 {data['prob_mean'] * 100:.5g}%。"
                f"行列从 0 开始，cell_id = 行 × 71 + 列 = {row} × 71 + {col}。" + "".join(parts)
            )
        return (
            f"{data['frame_time']} {scope}未平滑概率均值 {data['prob_mean']:.4%}，"
            f"最大 {data['prob_max']:.2%}（格点 {data['top_cells'][0]['cell_id']}），"
            f"概率 ≥ {data['query_threshold']:.7g} 的格点 {data['cells_ge_threshold']} 个，"
            f"≥ 0.35 的格点 {data['cells_ge_expose']} 个。" + "".join(parts)
        )
    return (
        f"{data['frame_time']} {scope}模拟概率均值 {data['prob_mean']:.4%}，"
        f"最大 {data['prob_max']:.2%}（格点 {data['top_cells'][0]['cell_id']}）。"
    )


def line(data):
    return data["frame_time"] + " " + verdict(data)


def ranking(data):
    dist = "、".join(f"{k} {data['level_distribution'][k]} 条" for k in "红橙黄蓝")
    count = len(data["rank"])
    total = sum(data["level_distribution"].values())
    label = f"按风险分列出前 {count} 条线路。" if count < total else ""
    return f"{data['frame_time']} 全网 {total} 条线路，{dist}。{label}" + " ".join(
        verdict(row) for row in data["rank"]
    )


def capabilities(data):
    start = parse_time(data["time"]["start"])
    end = parse_time(data["time"]["end_exclusive"])
    ranges = "".join(
        f" {r['product']} 第 {r['head']} 头（{r['window_kind']}）起报 [{r['start']}, {r['end_exclusive']})。"
        for r in data.get("forecast_ranges", [])
        if not data.get("forecast_errors")
    )
    return (
        f"北京时间 [{start:%Y-%m-%d}, {end:%Y-%m-%d})，"
        f"数据版本 {data['data_version']}，可查询" + "、".join(data["supported"]) + "。" + ranges
    )


RENDERERS = {
    "query_lightning": lightning,
    "query_grid_probability": grid,
    "assess_line_risk": line,
    "rank_risk_lines": ranking,
    "get_data_capabilities": capabilities,
}


def report_markdown(meta, evidence):
    """Render the entire document, including every table row, from cited evidence."""
    source = provider() if data_source() == "mock" else observations()
    by_tool = {ev["tool"]: ev for ev in reversed(evidence)}
    grid = by_tool["query_grid_probability"]
    rank = by_tool["rank_risk_lines"]
    strikes = by_tool["query_lightning"]
    g, r, s = (f"[{ev['id']}]" for ev in (grid, rank, strikes))
    focus = ""
    if risk := by_tool.get("assess_line_risk"):
        focus = f"关注线路 {risk['data']['verdict']} [{risk['id']}]\n\n"
        focus += "".join(
            f"{ev['summary']} [{ev['id']}]\n\n"
            for ev in evidence
            if ev["tool"] in ("query_grid_probability", "query_lightning")
            and ev["data"].get("line_id")
        )
    rows = rank["data"]["rank"]
    table = ["|线路|风险分|等级|暴露/总基数|", "|---|---:|---|---:|"]
    table.extend(
        f"|{i['line_id']}|{i['risk_score']:.4f}|{i['risk_level']}|{i['exposed_towers']}/{i['tower_count']}|"
        for i in rows
    )
    measures = [ev for ev in evidence if ev["tool"] == "search_measures"]
    recommendations = [
        f"- {ev['query']['line_id']} · {ev['query']['risk_level']}色 [{ev['id']}] {ev['summary']}"
        for ev in measures
    ]
    if meta["is_mock"]:
        recommendations = [
            f"- {ev['query']['risk_level']}色 [{ev['id']}] {ev['summary']}" for ev in measures
        ]
    else:
        # Machine-readable provenance for the standalone audit export.
        for ev in measures:
            recommendations.extend(
                f"- {r['measure_id']} priority={r['priority']}" for r in ev["data"]["items"]
            )
    if not measures:
        recommendations.append("本地措施库不可用，暂不提供建议。")
    mapping = "\n".join(
        f"- [{ev['id']}] {ev['tool']} → {', '.join(ev['sources'])}" for ev in evidence
    )
    return "\n\n".join(
        [
            "## 一、概况",
            f"{'教学模拟' if meta.get('is_mock') else '本地历史预测'} · {meta['frame_time']} · {meta['product']} · 接口 {source.version} · 65×71 格。{forecast_note(meta)} {g}",
            f"线路红、橙、黄下限分别为 0.50、0.35、0.20，其余蓝。暴露阈值 0.35。{r}",
            "## 二、风险研判",
            f"{grid['summary']} {g}\n\n{rank['summary']} {r}\n\n起报前{duration_label(meta['lookback_minutes'])} {strikes['summary']} {s}",
            "## 三、重点线路",
            f"逐塔取格点概率后求均值，乘以电压与历史故障系数。{r}",
            focus + "\n".join(table),
            "## 四、措施建议",
            "按目标线路的风险等级、历史档案和作业阶段筛选，具体执行条件须专业复核。",
            "\n".join(recommendations),
            "## 五、说明",
            usage_note() + report_risk_note(meta),
            mapping,
        ]
    )
