"""Reader-facing views of verified project evidence, shared by chat and Word."""

import hashlib
import json
from pathlib import Path

from agent.data_provider import ROOT, data_dir, parse_time, usage_note
from agent.durations import duration_label


def interval(start, end):
    a, b = parse_time(start), parse_time(end)
    return f"{a:%m月%d日 %H:%M} 至 " + (
        f"{b:%H:%M}" if a.date() == b.date() else f"{b:%m月%d日 %H:%M}"
    )


def project_path(directory, name):
    try:
        return (Path(directory) / name).relative_to(ROOT).as_posix()
    except ValueError:
        return name


def references(meta, evidence, selected, span):
    from agent.local_forecasts import root

    files = list(dict.fromkeys(s for e in evidence for s in e["sources"]))
    fields = [s for s in files if not s.endswith(".csv") and not s.endswith("/manifest.json")]
    locks = [s for s in files if s.endswith("/manifest.json")]
    line = meta.get("line_id") or "全部线路"
    refs = []
    if meta["is_mock"]:
        refs.append(("预测与台账", "教学模拟数据，不能代表实际线路。", fields))
    else:
        folder = root()
        label = (
            f"按起报时间和产品 {meta['product']} 的第 {meta['head']} 个预测输出，核对月索引、概率数据、校验表及模型清单。"
            if "month.json" in files
            else "按起报时间和预测时段核对索引、预测帧及风险表。"
        )
        refs.append(("预测与版本", label, [project_path(folder, s) for s in fields] + locks))
    for title, names, hint in [
        (
            "线路与杆塔",
            ("lines.csv", "towers.csv"),
            f"按线路编号 {line} 关联台账，用杆塔所在格点匹配预测。",
        ),
        (
            "历史观测",
            ("lightning_points_202606.csv",),
            f"按事件时间筛选起报前{span}，按格点编号匹配走廊。",
        ),
        (
            "措施依据",
            ("measures_library.csv", "regulations_index.csv"),
            selected or "按措施编号与规程索引核对。",
        ),
    ]:
        paths = [project_path(data_dir(), name) for name in names if name in files]
        if paths:
            refs.append((title, hint, paths))
    return [list(row) for row in refs]


def make_report(meta, evidence):
    def find(tool, line=None):
        return next(
            e["data"] for e in evidence if e["tool"] == tool and e["data"].get("line_id") == line
        )

    line = meta.get("line_id")
    rows = find("rank_risk_lines")["rank"]
    dist = find("rank_risk_lines")["level_distribution"]
    focus = find("assess_line_risk", line) if line else rows[0]
    grid, obs = find("query_grid_probability", line), find("query_lightning", line)
    area, history = find("query_grid_probability"), find("query_lightning")
    rank = next((i for i, r in enumerate(rows, 1) if r["line_id"] == focus["line_id"]), None)
    n = sum(dist.values())
    position = f"在 {n} 条线路中排第 {rank} 位" if rank else f"未进入全网前 {len(rows)} 位"
    level = focus["risk_level"]
    score = focus["risk_score"]
    exposed = focus["exposed_towers"]
    count = focus["tower_count"]
    origin = parse_time(meta["frame_time"])
    product = {"1h_3h": "短临累计预测", "1h_24": "逐小时预测", "3h_8": "三小时分段预测"}.get(
        meta["product"], "预测"
    )
    if meta.get("valid_start"):
        start, end = meta["valid_start"], meta["valid_end"]
        hours = int((parse_time(end) - parse_time(start)).total_seconds() / 3600)
        window = f"{product}（{hours} 小时）　{interval(start, end)}"
    else:
        window = "教学共享帧，未指定预测时段"
    minutes = meta["lookback_minutes"]
    span = "一小时" if minutes == 60 else duration_label(minutes)
    past = interval(obs["start_time"], obs["end_time"])
    scope = "走廊" if line else "全域"
    title = f"{line or '全网'} 雷电预警报告"
    label = (
        "教学模拟"
        if meta["is_mock"]
        else ("验证预览" if meta.get("stage") == "validation" else "历史回算")
    )
    issued = f"{origin:%Y年%m月%d日 %H:%M} 起报（北京时间）"
    subject = line or f"全网风险分最高的线路 {focus['line_id']}"
    lead = f"{subject} 为{level}色，风险分 {score:.4f}，{position}。"
    lead += f"共 {count} 基杆塔，" + (
        f"其中 {exposed} 基所在格点达到 35% 的暴露阈值。"
        if exposed
        else "没有杆塔所在格点达到 35% 的暴露阈值。"
    )
    if level == "蓝":
        lead += (
            f"风险分距黄色下限还差 {0.2 - score:.4f}。"
            if 0.2 - score >= 0.0001
            else "风险分接近黄色下限。"
        )
    peak = grid["top_cells"][0]
    cell = peak["cell_id"]
    hot = obs["hotspots"]
    strokes = obs["total_strokes"]
    observed = f"{past}，{scope}记录到 {strokes} 次落雷"
    if hot:
        if strokes == 1:
            observed += f"，位于格点 {hot[0]['cell_id']}"
        else:
            observed += f"，其中格点 {hot[0]['cell_id']} 有 {hot[0]['count']} 次"
        if obs.get("max_current_ka") is not None:
            observed += f"，最大绝对电流为 {obs['max_current_ka']:g} 千安"
    observed += "。"
    if line:
        observed += (
            f"同期全域共 {history['total_strokes']} 次，覆盖 {history['active_cells']} 个格点。"
        )
    diff = (grid["prob_mean"] - area["prob_mean"]) * 100
    forecast = f"{scope}格点平均落雷概率为 {grid['prob_mean']:.2%}"
    if line and abs(diff) >= 0.005:
        forecast += f"，比全域均值 {area['prob_mean']:.2%} {'高' if diff > 0 else '低'} {abs(diff):.2f} 个百分点"
    forecast += f"。{scope}峰值为 {grid['prob_max']:.2%}，出现在格点 {cell}。"
    comparison = [
        ["统计范围", f"前{span}落雷", "预测格均概率", "预测峰值", "峰值格点"],
        *(
            [
                [
                    line + " 走廊",
                    f"{strokes} 次",
                    f"{grid['prob_mean']:.2%}",
                    f"{grid['prob_max']:.2%}",
                    str(cell),
                ]
            ]
            if line
            else []
        ),
        [
            "全域",
            f"{history['total_strokes']} 次",
            f"{area['prob_mean']:.2%}",
            f"{area['prob_max']:.2%}",
            str(area["top_cells"][0]["cell_id"]),
        ],
    ]
    factors = focus.get("factors")
    method = "按每基杆塔所在格点取值，同格多塔分别计入。"
    if factors:
        method += f"{focus['line_id']} 的杆塔平均概率为 {focus['tower_prob_mean']:.2%}。按 {factors['voltage_kv']:g} 千伏和历史故障 {factors['historical_fault_count']} 次修正，电压系数为 {factors['voltage_factor']:g}，历史系数为 {factors['history_factor']:g}。"
        method += f"三项相乘后，风险分为 {score:.4f}。"
    else:
        method += f"杆塔平均概率为 {focus['tower_prob_mean']:.2%}，再乘以电压和历史故障系数。"
    distribution = (
        f"全网共 {n} 条线路，"
        + "、".join(f"{k}色 {dist[k]} 条" for k in "红橙黄蓝" if dist[k])
        + "。"
    )
    if line and rank and rank > 1:
        distribution += (
            f"{line} 比首位线路 {rows[0]['line_id']} 低 {rows[0]['risk_score'] - score:.4f} 分。"
        )
    attention = f"下一次起报时，复核格点 {cell} 的落雷概率"
    if hot and hot[0]["cell_id"] != cell:
        attention += f"，并对照此前有落雷的格点 {hot[0]['cell_id']}，分别跟踪两处变化。"
    elif hot:
        attention += "。该格点在起报前已有落雷记录，需关注后续变化。"
    else:
        attention += f"。此前{span}{scope}没有入格落雷记录，仍需跟踪后续观测。"
    advice = (
        f"先复核 {exposed} 基暴露杆塔对应的格点，再结合后续观测复评。"
        if exposed
        else "如出现新增暴露杆塔，或线路风险等级上升，重新核对相应区段。"
    )
    measures = [e for e in evidence if e["tool"] == "search_measures"]
    selected = next(
        (
            e["data"]["items"][0]
            for e in measures
            if e["data"]["items"] and e["query"].get("risk_level") == level
        ),
        None,
    )
    locator = ""
    if selected:
        code = selected["measure_id"]
        regs = "、".join(selected["reg_ids"])
        locator = f"{code}，{selected['citation']}。" + (
            f"对应规程索引 {regs}。" if regs else "项目资料未关联明确规程条款。"
        )
        advice += f"措施库 {code} 建议" + selected["measure_text"]
    elif not measures:
        advice += "本地措施库不可用，未引用具体措施。"
    else:
        advice += "措施库未检索到匹配条目。"
    basis = "项目按风险分划级，黄色、橙色、红色的下限依次为 0.20、0.35、0.50，低于 0.20 为蓝色。风险分不是跳闸概率。"
    ref = references(meta, evidence, locator, span)
    return dict(
        title=title,
        label=label,
        issued=issued,
        window=window,
        lead=lead,
        observed=observed,
        forecast=forecast,
        comparison=comparison,
        distribution=distribution,
        attention=attention,
        advice=advice,
        method=method,
        basis=basis,
        refs=ref,
        note=usage_note(),
        cells=grid["top_cells"][:3],
        scope=scope,
    )


def fingerprint(view):
    payload = json.dumps(view, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def chat_text(v):
    return "\n\n".join(
        [
            f"## {v['title']}",
            f"{v['label']}　{v['issued']}  \n{v['window']}",
            "**" + v["lead"] + "**",
            "### 实况与预测",
            v["observed"],
            v["forecast"],
            v["distribution"],
            "### 复核建议",
            v["attention"],
            v["advice"],
            "### 研判依据",
            v["method"],
            v["basis"],
            v["note"] + " 项目文件与取数位置见下方“数据来源”和 Word 报告。",
        ]
    )
