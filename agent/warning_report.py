"""Reader-facing views of verified project evidence, shared by chat and Word."""

import hashlib
import json
from pathlib import Path

from agent.data_provider import ROOT, data_dir, parse_time, usage_note
from agent.decision import corridor_note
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

    files = list(
        dict.fromkeys(s for e in evidence for s in e["sources"] if not s.startswith("knowledge/"))
    )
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
            ("lines.csv", "towers.csv", "faults.csv"),
            f"按线路编号 {line} 关联台账，用杆塔所在格点匹配预测。",
        ),
        (
            "历史观测",
            ("lightning_points_202606.csv",),
            f"按格点匹配起报前{span}，历史对照从六月初统计到起报前。",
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
    docs = sorted({s for e in evidence for s in e["sources"] if s.startswith("knowledge/")})
    if docs:
        refs.append(("条款原文", "按正文中的 K 编号核对 PDF 页码，条款摘要供复核。", docs))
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
    report_title = f"{line or '全网'} 雷电预警报告"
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
        method += f"{focus['line_id']} 的杆塔平均概率为 {focus['tower_prob_mean']:.2%}。按 {factors['voltage_kv']:g} 千伏和台账历史故障计数 {factors['historical_fault_count']} 修正，电压系数为 {factors['voltage_factor']:g}，历史系数为 {factors['history_factor']:g}。"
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
        attention += (
            f"。将该格点本轮的 {grid['prob_max']:.2%} 作为对照，核查新一轮观测是否仍在此集中。"
        )
    else:
        attention += f"。此前{span}{scope}没有入格落雷记录，仍需跟踪后续观测。"
    # Each number and recommendation is bound to the actual tool response, not
    # to a position in a fixed set of ten sources.
    citations = {}
    tags = {}
    measures = None
    for e in evidence:
        tag = e["id"]
        d = e["data"]
        tool = e["tool"]
        target = d.get("line_id")
        tags[tool, target] = f"[{tag}]"
        name = target or "全域"
        if tool == "search_measures":
            if meta["is_mock"]:
                if e["query"]["risk_level"] == level:
                    measures = d
                    mock_tag = f"[{tag}]"
                citations[tag] = dict(
                    title="模拟分级措施", detail=e["summary"], sources=e["sources"]
                )
                continue
            measures = d
            profile = d.get("profile") or {}
            detail = "、".join(i["measure_id"] for i in d["items"]) or "无匹配条目"
            if profile:
                detail += f"。{profile['line']}，仅查 {profile['cutoff']} 之前的明细。"
                detail += corridor_note(profile)
                detail += "；".join(
                    r["fault_id"] + " " + r["fault_type"] + " · " + r["measure_category"]
                    for r in profile["history"]
                )
            title = "线路档案与措施筛选"
            citations.update(d.get("cards", {}))
            for item in d["items"]:
                citations[item["measure_id"]] = dict(
                    title=item["phase"] + " · " + item["citation"],
                    detail=item["measure_text"]
                    + " 适用 "
                    + item["applicable_voltage"]
                    + "。"
                    + (
                        "规程索引 " + "、".join(item["reg_ids"]) + "，未核对条文。"
                        if item["reg_ids"]
                        else "项目措施库条目。"
                    ),
                    sources=[
                        s
                        for s in e["sources"]
                        if s in ("measures_library.csv", "regulations_index.csv")
                    ],
                )
        elif tool == "query_lightning":
            title = name + " · 历史落雷"
            detail = f"{interval(d['start_time'], d['end_time'])}，{d['total_strokes']} 次，{d['active_cells']} 个活跃格点。"
        elif tool == "query_grid_probability":
            title = name + " · 格点概率"
            detail = f"{window}，均值 {d['prob_mean']:.2%}，峰值 {d['prob_max']:.2%}。"
        elif tool == "rank_risk_lines":
            title = "全网线路排行"
            detail = f"{window}，共 {n} 条，首位 {rows[0]['line_id']}，风险分 {rows[0]['risk_score']:.4f}。"
        else:
            title = name + " · 线路风险"
            detail = f"杆塔平均概率 {d['tower_prob_mean']:.2%}，暴露 {d['exposed_towers']}/{d['tower_count']} 基，风险分 {d['risk_score']:.4f}。"
        citations[tag] = dict(
            title=title,
            detail=detail,
            sources=[s for s in e["sources"] if not s.startswith("knowledge/")],
        )
    rank_tag = tags["rank_risk_lines", None]
    risk_tag = tags.get(("assess_line_risk", line), rank_tag)
    obs_tag = tags["query_lightning", line]
    grid_tag = tags["query_grid_probability", line]

    def cite(*keys):
        return "".join(dict.fromkeys(keys))

    def card(key):
        return f"[{key}]" if key in citations else ""

    lead += f"暴露占比 {exposed / count:.1%}。" + cite(risk_tag, rank_tag)
    observed += cite(obs_tag, tags["query_lightning", None])
    forecast += cite(grid_tag, tags["query_grid_probability", None])
    distribution += rank_tag
    if factors:
        method += " 台账计数为模型固定输入，不代表起报前已确认的雷击次数。"
    if level != "蓝" and exposed == 0:
        method += " 虽无单格达到暴露阈值，但等级取决于修正后的线路均值，仍可能达到黄色及以上。"
    elif level == "蓝" and exposed:
        method += " 线路均值较低，但局部格点仍有暴露，不能仅按全线等级排除局部风险。"
    method += risk_tag
    attention += cite(grid_tag, obs_tag)
    if meta.get("valid_start") and parse_time(meta["valid_start"]) > origin:
        attention += (
            f" 该预测段从 {parse_time(meta['valid_start']):%m月%d日 %H:%M} 才开始，交接班时先查覆盖当前时段的产品，临近该窗口再复核。"
            + grid_tag
        )
    if not line:
        attention += " 全域热点不能直接归入首位线路，须先核对线路走廊。" + rank_tag
    # Compare equal-length sections only; clipped first/last 15-minute bins
    # are never presented as a trend.
    frames = obs.get("frames", [])
    if strokes and len(frames) >= 2 and len(frames) * 15 == minutes and len(frames) % 2 == 0:
        mid = len(frames) // 2
        a = sum(f["count"] for f in frames[:mid])
        b = strokes - a
        observed += (
            f" {scope}前、后各 {duration_label(minutes // 2)} 分别有 {a} 次和 {b} 次。" + obs_tag
        )
    hotspot = "、".join(f"{c['cell_id']}（{c['probability']:.2%}）" for c in grid["top_cells"][:3])
    contrast = f"{scope}概率排名靠前的格点为 {hotspot}。" + grid_tag
    if hot:
        contrast += (
            f" 观测首位格点 {hot[0]['cell_id']} 占{scope}落雷的 {hot[0]['count'] / strokes:.1%}。"
            + obs_tag
        )
        contrast += (
            "两者首位重合，优先比对该格后续变化。"
            if hot[0]["cell_id"] == cell
            else "两者首位不同，不能仅凭这两个位置判断雷暴移动方向。"
        ) + cite(obs_tag, grid_tag)
    ladder = {"蓝": ("黄", 0.20), "黄": ("橙", 0.35), "橙": ("红", 0.50)}
    if level in ladder and level != "蓝":
        higher, threshold = ladder[level]
        lead += f" 距{higher}色下限还差 {threshold - score:.4f} 分。" + risk_tag
    if level == "红":
        lead += (
            f" 超出红色下限 {score - 0.5:.4f} 分。" if score - 0.5 >= 0.0001 else " 达到红色下限。"
        ) + risk_tag
    actions = []
    locator = ""
    if meta["is_mock"]:
        actions.append(
            (
                "模拟分级",
                measures["items"][0]["measure_text"] + mock_tag
                if measures and measures["items"]
                else "无对应模拟措施。",
            )
        )
        for e in evidence:
            if e["tool"] == "search_measures" and e["data"] is not measures:
                actions.append(
                    (
                        e["query"]["risk_level"] + "色预案",
                        (
                            e["data"]["items"][0]["measure_text"]
                            if e["data"]["items"]
                            else "无匹配条目。"
                        )
                        + f"[{e['id']}]",
                    )
                )
    elif measures and measures["items"]:
        records = measures["items"]
        archive = measures.get("profile") or {}
        tag = tags["search_measures", None]
        locator = "、".join(r["measure_id"] for r in records) + "。结合历史记录和阶段筛选。"
        detail = "；".join(
            f"{r['fault_time'][:10]} {r['fault_id']} {r['fault_type']}"
            for r in archive.get("history", [])[:3]
        )
        if not detail:
            detail = "无可核验的既往明细，不能据此排除隐患"
        actions.append(("档案核对", f"{focus['line_id']} 在起报前的记录为 {detail}。" + tag))
        if (
            archive
            and archive["corridor"]["total"]
            and archive["start"] != parse_time(obs["start_time"]).strftime("%Y-%m-%d %H:%M")
        ):
            now = archive["corridor"]
            baseline = corridor_note(archive)
            if line:
                baseline += (
                    "本轮峰值也在该格，先查对应区段的历史工单。"
                    if now["peak"] == cell
                    else f"本轮峰值在格点 {cell}，应与六月以来的高频格分开核查。"
                ) + grid_tag
            actions.append(("历史对照", baseline + tag))
        for row in records:
            code = row["measure_id"]
            text = row["why"]
            if code in ("M018", "M015"):
                text += risk_tag if code=="M015" else (grid_tag if line else tag)
            elif code == "M007":
                text += obs_tag if line else tag
            else:
                text += tag
            actions.append((row["phase"], text + card(code) + card(row.get("card"))))
    else:
        actions.append(
            (
                "资料缺口",
                "本地措施库不可用，未引用具体措施。"
                if not measures
                else "措施库未检索到匹配条目。" + tags["search_measures", None],
            )
        )
    if card("K3"):
        actions.append(
            ("作业边界", "雷电时禁止登塔和就地倒闸。格点预报不能作为现场作业许可。" + card("K3"))
        )
    advice = "\n".join(f"{label}　{text}" for label, text in actions)
    basis = "项目按风险分划级，黄色、橙色、红色的下限依次为 0.20、0.35、0.50，低于 0.20 为蓝色。风险分不是跳闸概率。"
    basis += " 项目分级不等同于气象台发布的雷电预警信号。" + card("K1")
    ref = references(meta, evidence, locator, span)
    return dict(
        title=report_title,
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
        ranking=[
            [
                r["line_id"],
                f"{r['risk_score']:.4f}",
                r["risk_level"] + "色",
                f"{r['exposed_towers']}/{r['tower_count']}",
            ]
            for r in rows[: meta.get("top_n", 3)]
        ],
        citations=citations,
        rank_tag=rank_tag,
        contrast=contrast,
        actions=actions,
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
            "### 一、概况",
            "**" + v["lead"] + "**",
            "### 二、实况与预测",
            v["observed"],
            v["forecast"],
            v["distribution"],
            v["contrast"],
            "### 三、重点线路",
            "全网按风险分降序排列。" + v["rank_tag"],
            (
                "|线路|风险分|等级|暴露杆塔 / 总数|\n|---|---:|---|---:|\n"
                + "\n".join("|" + "|".join(r) + "|" for r in v["ranking"])
            )
            if v["ranking"]
            else v["method"],
            "### 四、复核建议",
            v["attention"],
            "\n\n".join(f"**{label}**　{text}" for label, text in v["actions"]),
            "### 五、研判依据",
            v["method"] if v["ranking"] else "",
            v["basis"],
            v["note"],
        ]
    )
