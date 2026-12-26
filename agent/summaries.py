"""Render claims from structured tool fields. The verifier repeats this at the trust boundary."""

from agent.data_provider import parse_time


def verdict(row):
    return (
        f"{row['line_id']} 模拟走廊风险{row['risk_level']}色，风险分 {row['risk_score']:.4f}，"
        f"暴露杆塔 {row['exposed_towers']}/{row['tower_count']} 基。"
    )


def lightning(data):
    start, end = (parse_time(data[key]) for key in ("start_time", "end_time"))
    summary = (
        f"{data['line_id'] or '全域'} 北京时间 [{start.isoformat(' ')}, {end.isoformat(' ')}) "
        f"{'模拟' if data['is_mock'] else '入格'}落雷 {data['total_strokes']} 次，活跃格 {data['active_cells']} 个。"
    )
    if not data["is_mock"]:
        peak = data["max_current_ka"]
        summary += f"正闪 {data['positive']} 次，负闪 {data['negative']} 次。"
        summary += f"最大绝对电流 {peak:g} kA。" if peak is not None else "无落雷，无电流峰值。"
        if data["hotspots"]:
            summary += (
                "热点格点（编号与次数）"
                + "、".join(f"{c['cell_id']}（{c['count']} 次）" for c in data["hotspots"])
                + "。"
            )
    return summary


def grid(data):
    cell = data["cell_id"]
    scope = data["line_id"] or (f"格点 {cell}" if cell is not None else "全域")
    return (
        f"{data['frame_time']} {scope}模拟概率均值 {data['prob_mean']:.4%}，"
        f"最大 {data['prob_max']:.2%}（格点 {data['top_cells'][0]['cell_id']}）。"
    )


def line(data):
    return data["frame_time"] + " " + verdict(data)


def ranking(data):
    dist = "、".join(f"{k} {data['level_distribution'][k]} 条" for k in "红橙黄蓝")
    return data["frame_time"] + " " + dist + "。" + " ".join(verdict(row) for row in data["rank"])


def capabilities(data):
    start = parse_time(data["time"]["start"])
    end = parse_time(data["time"]["end_exclusive"])
    return (
        f"北京时间 [{start:%Y-%m-%d}, {end:%Y-%m-%d})，"
        f"数据版本 {data['data_version']}，可查询" + "、".join(data["supported"]) + "。"
    )


RENDERERS = {
    "query_lightning": lightning,
    "query_grid_probability": grid,
    "assess_line_risk": line,
    "rank_risk_lines": ranking,
    "get_data_capabilities": capabilities,
}
