"""Local, evidence-based decision support. Never infer equipment state from grid data."""

import hashlib
import json

from agent.data_provider import (
    ROOT,
    ToolInputError,
    data_dir,
    observations,
    parse_time,
    read_json,
)

DIR = ROOT / "knowledge"
try:
    INDEX = json.loads((DIR / "index.json").read_text(encoding="utf8"))
    if not isinstance(INDEX, dict) or not all(
        isinstance(INDEX.get(k), dict) for k in ("documents", "cards")
    ):
        raise ValueError
except (OSError, ValueError):
    # Keep unrelated observation tools usable when the supplement is absent.
    INDEX = {"documents": {}, "cards": {}}
DOCUMENTS = INDEX["documents"]
CARDS = INDEX["cards"]


def pdf_path(key):
    if key not in DOCUMENTS:
        return None
    path = DIR / (key + ".pdf")
    try:
        if hashlib.sha256(path.read_bytes()).hexdigest() == DOCUMENTS[key]["sha256"]:
            return path
    except OSError:
        pass
    return None


def references(keys):
    out = {}
    available = {}
    for key in dict.fromkeys(keys):
        if key not in CARDS:
            continue
        row = CARDS[key]
        code = row["doc"]
        doc = DOCUMENTS[code]
        if code not in available:
            available[code] = bool(pdf_path(code))
        out[key] = dict(
            title=doc["issuer"] + "《" + doc["title"] + "》",
            detail=row["section"] + "。" + row["summary"],
            sources=[f"knowledge/{code}.pdf"]
            if available[code]
            else ["本地原文缺失或校验失败，仅有条款摘要"],
            pdf=code if available[code] else None,
            page=row["page"],
        )
    return out


def profile(line, as_of=None, forecast=None, lookback_minutes=None):
    src = observations()
    cells = src.line(line)["cells"]
    if src.is_mock:
        return {}, []
    import polars as pl

    from agent import local_observations as local

    end = parse_time(as_of) if as_of else src.end
    if not src.start <= end <= src.end:
        raise ToolInputError("措施分析时间不在本地历史范围内。")
    manifest = read_json(local.MANIFEST)
    lines = local.read_table(
        data_dir(), local.LINES, {"line_id": pl.String, "voltage_kv": pl.Float64}, manifest
    )
    kv = lines.filter(pl.col("line_id") == line)["voltage_kv"].item()
    sources = [local.LINES, local.TOWERS, local.POINTS]
    history = []
    if "faults.csv" in manifest and (data_dir() / "faults.csv").is_file():
        table = local.read_table(
            data_dir(),
            "faults.csv",
            dict.fromkeys(
                ["fault_id", "line_id", "fault_time", "fault_type", "measure_category"], pl.String
            ),
            manifest,
        )
        history = [
            r
            for r in table.sort("fault_time", descending=True).to_dicts()
            if r["line_id"] == line and parse_time(r["fault_time"]) < end
        ]
        sources.append("faults.csv")
    # No implicit forecast. For historical queries, never look past the issue time.
    p = dict(
        line=line,
        kv=kv,
        towers=len(cells),
        corridor=src.corridor_history(line, end),
        start=src.start.strftime("%Y-%m-%d %H:%M"),
        cells=len(set(cells)),
        history=history,
        has_archive="faults.csv" in sources,
        cutoff=end.strftime("%Y-%m-%d %H:%M"),
    )
    if as_of and (forecast or lookback_minutes):
        from datetime import timedelta

        from agent.durations import duration_label
        length=lookback_minutes or min(180,int((end-src.start).total_seconds()//60))
        if length:
            start=end-timedelta(minutes=length)
            if start<src.start:
                raise ToolInputError("起报前实况数据不足，请缩短回看时长。")
            p["recent"]=dict(**src.corridor_history(line,end,start),minutes=length,span=duration_label(length))
    if forecast and as_of:
        from agent.data_provider import align

        if align(end) != end:
            raise ToolInputError("预测按 15 分钟起报，请选择对齐的起报时刻。")
        from agent.local_forecasts import result

        args = dict(line_id=line, time=as_of, forecast=forecast)
        risk, _, files = result("assess_line_risk", args)
        grid, _, _ = result("query_grid_probability", args)
        p["peak"] = grid["top_cells"][0]
        p["peak_towers"]=cells.count(p["peak"]["cell_id"])
        p["threshold"]=grid["query_threshold"]
        p["above"]=grid["cells_ge_threshold"]
        sources.extend(files)
        p["prediction"] = {
            k: risk[k]
            for k in (
                "frame_time",
                "valid_start",
                "valid_end",
                "risk_score",
                "risk_level",
                "exposed_towers",
                "product",
                "head",
            )
        }
    return p, sources


def annotate(items, p, level, query=None):
    """Match evidence to the text of voltage-compatible entries, without filling a quota."""
    hits = {}
    recent = p.get("recent", {})
    risk = p.get("prediction", {})
    peak = p.get("peak", {})
    history = p.get("history", [])
    def match(term, weight, phase, why, keywords):
        # A match must exist in the actual local library. A category in the
        # fault log is evidence to check a work order, never proof of completion.
        cards = {key:sum(word in row["keywords"].split() for word in keywords.split())
                 for key,row in CARDS.items()}
        card = max(cards,key=cards.get) if any(cards.values()) else None
        for row in items:
            if term in row["measure_text"] and weight > hits.get(row["measure_id"],0):
                hits[row["measure_id"]]=weight
                row.update(phase=phase,why=why,card=card)
    if risk:
        cell=peak["cell_id"]
        prob=peak["probability"]
        exposed=risk["exposed_towers"]
        window=risk["valid_start"][5:16].replace("T"," ")+" 至 "+risk["valid_end"][5:16].replace("T"," ")
        if exposed or level in ("黄","橙","红"):
            response={"红":"向值班负责人核对重要用户保障及应急资源准备情况",
                      "橙":"优先核对重叠作业计划，风险分达到 0.50 时复核响应条件",
                      "黄":"核对该时段的户外作业清单，风险分达到 0.35 时复核响应级别",
                      "蓝":"先核对局部暴露区段的作业清单，不能用全线均值排除局部风险"}[level]
            match("预警联动",110,"预警联动",f"{window}，{p['line']} 为{level}色，暴露 {exposed}/{p['towers']} 基。{response}。以属地气象台发布和解除的信号为准。","预警 联动 值守")
        if recent.get("total"):
            match("线路特巡",100,"雨后复核",
                f"起报前{recent['span']}，格点 {recent['peak']} 占走廊落雷 {recent['peak_count']}/{recent['total']} 次。先比对该格覆盖区段的动作记录；待雷雨结束、安全条件及审批满足后，按异常线索核查避雷器计数和绝缘子放电痕迹。","巡视 雷雨 安全")
        if p["above"]:
            match("风险分级",65,"峰值跟踪",
                f"{p['above']}/{p['cells']} 个格点达到模型阈值 {p['threshold']:.2%}，峰值格 {cell}（{prob:.2%}）覆盖 {p['peak_towers']} 基。下一起报对照该格与 35% 暴露阈值，记录新增或解除暴露的区段。","落雷 监测 预报")
    for record in history:
        fid=record["fault_id"]
        kind=record["fault_type"]
        category=record["measure_category"]
        if kind=="雷击断线":
            match("雷击断线",90,"断线复盘",f"{fid} 记录雷击断线。调取断线点、导线类型和修复工单，核对是否仍有同型薄弱区段。仅在确认架空绝缘导线及适用条件后评估防弧金具。","防雷 绝缘 评估")
        elif kind=="雷击绝缘受损":
            match("雷击损坏的绝缘子",90,"绝缘复验",f"{fid} 记录绝缘受损。核对故障相别、已更换的绝缘子及耐压试验结果，若同段重复受损，再复核绝缘配合。","绝缘 防雷 评估")
        if "接地" in category:
            match("接地电阻",80,"接地复测",f"{fid} 的措施栏涉及接地整治。按原测点对照土壤条件、接地电阻前后实测值与引下线检查记录，缺少复测结论时先补证。","接地 测量 降阻")
        if "固定间隙" in category:
            match("固定间隙",78,"保护间隙核验",f"{fid} 的措施栏列有固定间隙保护器。对照断面图、设计整定值和验收记录，确认保护范围是否覆盖原故障段，不能据此认定已装设。","保护器 防雷 评估")
        if "避雷器" in category:
            match("更换线路避雷器",78,"避雷器核对",f"{fid} 涉及避雷器加装或更换。核对设备编号、投运记录与动作计数，若与故障区段不一致，先核实保护范围。","避雷器 防雷 评估")
        if "待查" in kind:
            match("故障台账",72,"故障复盘",f"{fid} 原因待查。将 {record['fault_time']} 的故障时标与录波、同期落雷及查线结论对齐，缺少佐证时保留待查状态。","录波 故障 复盘")
        if "差异化" in category:
            match("差异化防雷",54,"改造核验",f"按 {fid} 的改造类别追溯设计及验收范围，对照历史高频区段核实是否存在遗漏，不以格点次数直接决定改造。","防雷 改造 评估")
    if p and not hits and not query:
        zone=p["corridor"]
        scope=f"格点 {zone['peak']} 覆盖区段（累计 {zone['peak_count']} 次落雷）" if zone["total"] else p["line"]
        match("专项排查",40,"缺陷核查",f"先调取{scope}的防雷设施检测报告，按未销项缺陷核对整改复测情况。现有证据不足以指定改造设备。","检测 隐患 整改")
    if hits and not query:
        items=[r for r in items if r["measure_id"] in hits]
    for row in items:
        if row["measure_id"] not in hits:
            row.update(phase="库内备选",why="须依据现场检测和适用规程确认条件。",card=None)
    return sorted(items,key=lambda r:(-hits.get(r["measure_id"],0),r["priority"],r["measure_id"]))


def describe(p):
    if not p:
        return ""
    s = f"{p['line']} · {p['kv']:g} kV，{p['towers']} 基杆塔分布在 {p['cells']} 个格点。"
    if not p["has_archive"]:
        s += "缺少可核验的故障明细。"
    else:
        s += f"在 {p['cutoff']} 之前，台账有 {len(p['history'])} 条记录。"
        s += "；".join(
            f"{r['fault_time'][:10]} {r['fault_id']} {r['fault_type']}" for r in p["history"][:3]
        )
    s += "\n\n" + corridor_note(p)
    if recent:=p.get("recent"):
        s+=f" 截止前{recent['span']}走廊记录 {recent['total']} 次落雷。"
    if risk := p.get("prediction"):
        s += f"\n\n{risk['frame_time'][:16].replace('T', ' ')} 起报，{risk['product']} 第 {risk['head']} 头，{risk['valid_start'][5:16].replace('T', ' ')} 至 {risk['valid_end'][5:16].replace('T', ' ')} 为{risk['risk_level']}色，风险分 {risk['risk_score']:.4f}，暴露 {risk['exposed_towers']}/{p['towers']} 基。"
        peak = p["peak"]
        s += f" 预测峰值位于格点 {peak['cell_id']}（{peak['probability']:.2%}）。"
        if p["corridor"]["total"]:
            s += (
                "与历史首位格点重合，优先比对这一格。"
                if peak["cell_id"] == p["corridor"]["peak"]
                else "与历史首位格点不同，本轮分别核对两处。"
            )
        if not p["above"] and not risk["exposed_towers"]:
            s+=f" 峰值低于该产品阈值 {p['threshold']:.2%}，优先核查存量隐患。"
    else:
        s += "\n\n本次按历史档案筛选，未指定预测窗口。"
    return s


def corridor_note(p):
    zone = p["corridor"]
    s = f"{p['start']} 至 {p['cutoff']}（不含截止时刻），走廊 {p['cells']} 个格点中 {zone['active']} 个有落雷，共 {zone['total']} 次。"
    if zone["total"]:
        s += f"格点 {zone['peak']} 最多，{zone['peak_count']} 次（{zone['peak_count'] / zone['total']:.1%}）。"
    return s
