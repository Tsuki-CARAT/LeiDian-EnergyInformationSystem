"""Local read-only desk questions. Never send screen data or observations to a model."""

import re
from datetime import timedelta

from agent.data_provider import DataError, ToolInputError, align, observations, parse_time
from agent.forecast import HEAD, PRODUCT, forecast_args, selection
from agent.forecast_verification import verify_window
from agent.observation_requests import LINE, TIME, normalize_question, parse_times
from agent.planner import Plan, make_plan, requests_current

CAP = ("get_data_capabilities", {})
CHECK = re.compile(
    r"POD|FAR|CSI|校验|同窗对照|实际落雷对照|分级(?:怎么|怎样|分布|是什么|情况|统计|如何|结果|数量|格数|$|[？?])",
    re.I,
)
TOPICS = {
    "labels": (
        "三类产品的标签窗口",
        "逐小时（1h×24）每头对应连续 4 帧，即 1 小时。三小时分段（3h×8）每头对应 12 帧，即 3 小时。"
        "两类分段产品各覆盖 24 小时。双头（1h&3h）分别从起报时刻累计未来 1 小时和 3 小时，窗口重叠。"
        "每帧 15 分钟，窗口内有入格落雷记为正例。",
        "agent/forecast.py",
    ),
    "threshold": (
        "模型阈值如何确定",
        "每个产品和预测头在验证集（val）上按 CSI 最大值选择阈值 τ*（argmax CSI），测试集（test）只报告效果，不参与调参。"
        "校验使用冻结的模型阈值。显示阈值只影响绘图，杆塔暴露另按 35% 判定。",
        "model_training/experiments/issue10/frozen/manifest.json",
    ),
    "heat": (
        "热力图显示口径",
        "高斯平滑用于减少相邻格点的视觉跳变。默认 σ 为 1.2，显示调节范围 0–3，0 关闭平滑。"
        "阈值以下逐渐透明，避免硬切边。格网第 0 行在南侧，绘制时转换纵向坐标以保持上北下南。"
        "显示参数不改变原始概率、预测校验或线路风险。",
        "dashboard/src/atlas/surface.ts",
    ),
}


def desk_plan(query, previous, frame, base):
    if base.refuse or base.prompt_reason == "unsupported_horizon":
        return None
    q = normalize_question(query.strip())

    def info(key):
        return Plan({}, [CAP], action=key)

    if re.search("热力图|北向翻行|平滑参数|透明过渡", q) and re.search(
        "为什么|如何|说明|参数|怎么|平滑|过渡", q
    ):
        return info("heat")
    if "阈值" in q and re.search(r"选|确定|调参|验证集|test|val|怎么定", q, re.I):
        return info("threshold")
    if re.search(r"标签|产品.*(?:区别|差异)|双头.*(?:区别|定义)", q) and not CHECK.search(q):
        return info("labels")
    if re.search(r"回放|实时|当前|现在", q) and re.search(
        "进度|暂停|播放到|还在实时|结束了吗|断流|还在播", q
    ):
        return info("playback")
    follow = previous.get("pending_check") or (
        previous.get("checked_window")
        and (
            PRODUCT.search(q) or HEAD.search(q) or TIME.search(q) or re.search(r"再看|切换|切到", q)
        )
    )
    if not CHECK.search(q) and not (
        follow and not re.search("线路|报告|实况|风险|措施|落雷|格点|历史|预警|概率|FDR", q, re.I)
    ):
        return None
    if re.search(r"线路风险分级|风险等级|线路分级|预警报告", q):
        return None
    if re.search("不足|末尾|月底", q) and not TIME.search(q):
        return info("coverage")
    if LINE.search(q) or "走廊" in q or "cell_id" in q.lower():
        return Plan(
            {}, [CAP], refuse="当前同窗校验只支持全域，不能作为线路或单格指标。请改问全域预测校验。"
        )
    try:
        if (
            follow
            and not TIME.search(q)
            and base.context.get("time")
            and re.fullmatch(r"(?:再看|改成|换到)?\s*\d{1,2}:\d\d[?？。]?", q)
        ):
            q = base.context["time"]
        # A clock without a date is a pending issue time, not permission to
        # reuse an unrelated observation or the workstation date.
        without_product = PRODUCT.sub("，", q)
        clocks = re.findall(r"(?<![\d:])\d{1,2}:\d\d(?![\d:])", without_product)
        if (
            not TIME.search(q)
            and len(clocks) == 1
            and not re.search(r"\d{4}-\d\d-\d\d|月|日|号", q)
        ):
            clock = clocks[0].zfill(5)
            if follow and previous.get("time"):
                without_product = without_product.replace(
                    clocks[0], f"{parse_time(previous['time']):%Y-%m-%d} {clock}"
                )
            else:
                context = dict(
                    intent="grid", pending_check=True, issue_clock=clock, **selection(q, previous)
                )
                return Plan(
                    context,
                    [],
                    f"全域预测校验要核对哪一天 {clock} 的起报结果？",
                    prompt_reason="batch_date",
                )
        dates = parse_times(without_product)
        if len(dates) > 1:
            return Plan({}, [], "请只指定一个预测起报时刻。")
        choice = selection(q, previous)
        when = dates[0] if dates else frame if requests_current(q) else previous.get("time")
        ctx = dict(intent="grid", time=when, pending_check=True, **choice)
        if when and parse_time(when) != align(parse_time(when)):
            ctx["requested_time"] = ctx.pop("time")
            return Plan(
                ctx,
                [],
                "预测校验按 15 分钟起报，请确认要核对的起报时刻。",
                prompt_reason="unaligned",
            )
        if not when or not choice.get("product") or not choice.get("head"):
            if not when:
                question = "要校验全域哪个起报时刻的预测？请提供日期和时间。"
            elif not choice.get("product"):
                question = f"要校验 {parse_time(when):%Y-%m-%d %H:%M} 起报的哪种预测产品和时段？"
            else:
                question = (
                    f"要校验 {parse_time(when):%Y-%m-%d %H:%M} 起报的 {choice['product']} 第几头？"
                )
            return Plan(ctx, [], question)
        forecast_args(ctx)
        ctx.pop("pending_check")
        ctx["checked_window"] = True
        return Plan(ctx, [CAP], action="verification")
    except (ToolInputError, OverflowError) as e:
        return Plan({}, [], str(e) if isinstance(e, ToolInputError) else "起报时间越界。")


def verified_screen(ctx):
    # Post-event data stay separate from forecasts. Reuse the dashboard's exact verifier.
    selection = {k: ctx[k] for k in ("product", "head")}
    v = verify_window(ctx["time"], selection)
    m = v["meta"]
    if any(
        m.get(k) != ctx[k] for k in ("product", "head", "valid_start", "valid_end")
    ) or parse_time(m["frame_time"]) != parse_time(ctx["time"]):
        raise DataError("校验结果与查询时段不一致，请重新载入预测。")
    counts = sum(v["actual_count"], [])
    metrics = v["metrics"]
    rows = []
    labels = {
        "probability": "概率",
        "conditional_count": "条件次数",
        "conditional_peak_ka": "绝对峰值电流",
    }
    bands = {}
    for key, name in labels.items():
        cuts = v["grade_lower_bounds"][key]
        grades = sum(v["grades"][key], [])
        dist = [
            sum(
                g == j and (key == "probability" or c > 0)
                for g, c in zip(grades, counts, strict=True)
            )
            for j in range(1, 5)
        ]
        bands[key] = dict(bounds=cuts, counts=dist)
        label = " / ".join(f"{x:.0%}" if key == "probability" else str(x) for x in cuts)
        unit = {"probability": "", "conditional_count": " 次", "conditional_peak_ka": " kA"}[key]
        rows.append("|" + name + "|" + label + unit + "|" + "|".join(map(str, dist)) + "|")

    def ratio(k):
        return f"{metrics[k]:.4f}" if metrics[k] is not None else "无定义（分母为零）"

    text = "\n".join(
        [
            f"### 同窗校验 · {m['product']} 第 {m['head']} 头",
            f"北京时间 {m['valid_start'][:16].replace('T', ' ')} 至 {m['valid_end'][:16].replace('T', ' ')}，不含截止时刻。模型阈值 {m['threshold']:.4%}。",
            f"同窗实况共 {sum(counts)} 次入格落雷，{sum(c > 0 for c in counts)} 个活跃格。",
            "",
            "|命中|空报|漏报|POD|FAR|CSI|",
            "|---:|---:|---:|---:|---:|---:|",
            f"|{metrics['tp']}|{metrics['fp']}|{metrics['fn']}|{ratio('POD')}|{ratio('FAR')}|{ratio('CSI')}|",
            "",
            "### 预测分级 · 格点数",
            "",
            "|指标|分界值|一档|二档|三档|四档|",
            "|---|---|---:|---:|---:|---:|",
            *rows,
            "",
            "从低到高分档，等于分界值归入较高档。概率按全域，条件次数与强度仅统计同窗实况有雷格。强度为绝对值，预测不区分正闪、负闪。",
            "分档沿用大屏显示配置，校验采用该预测头的冻结阈值。仅用于事后核验。",
        ]
    )
    return (
        dict(
            meta=m,
            metrics=metrics,
            bands=bands,
            total_strokes=sum(counts),
            active_cells=sum(c > 0 for c in counts),
        ),
        text,
        v["sources"],
    )


def annotate(plan, result, frame, screen):
    """Attach a separately identified local lookup to the capability check, before streaming."""
    key = plan.action
    data = result["data"]
    if key in TOPICS:
        title, text, source = TOPICS[key]
        result["sources"] = [*result["sources"], source]
        text = f"### {title}\n\n{text}"
    elif key == "verification":
        try:
            lookup, text, sources = verified_screen(plan.context)
        except (ToolInputError, DataError) as exc:
            text = f"无法完成同窗校验。{exc} 需要覆盖整个预测有效窗的实况标签，请选择更早且有完整观测的起报时间。"
            lookup = dict(unavailable=True, reason=str(exc))
            sources = []
        data["verification"] = lookup
        result["sources"] = sorted(
            set(result["sources"] + sources + ["agent/forecast_verification.py"])
        )
    elif key == "coverage":
        end = parse_time(data["time"]["end_exclusive"])
        text = f"观测截至北京时间 {end:%Y-%m-%d %H:%M}（不含）。若剩余不足 96 帧，无法完整校验未来 24 小时。只能核对有效窗全部落在观测范围内的预测头，缺失标签不能按零次落雷处理。"
    elif key == "playback":
        text = replay_note(frame, screen)
        if frame and screen in ("snapshot", "following"):
            text += " 每次发送时按当时的帧查询。可在实时查询面板锁定本帧或继续回放。"
        elif frame:
            text += (
                " 可在历史回放页点击暂停或播放，实时监测页可停止回放。切到问答后保留切页时的快照。"
            )
    else:
        return
    data["desk_answer"] = text
    result["summary"] = text


def replay_note(frame, screen=None):
    if not frame:
        desc = {
            "connecting": "正在连接，尚未收到有效观测",
            "ended": "已结束，已清空最后一帧",
            "disconnected": "连接中断，等待重新连接",
            "stopped": "已停止，没有可用帧",
        }.get(screen, "尚无可用帧，等待数据")
        return f"历史回放（SSE）{desc}。请重新开始回放或指定历史时段。"
    try:
        t = parse_time(frame)
    except ToolInputError:
        return "历史回放帧无效，请重新开始回放。"
    label = {
        "history": "历史回放快照",
        "forecast": "预测大屏快照",
        "snapshot": "历史回放（SSE）· 已锁定快照",
        "following": "历史回放（SSE）· 发送时快照",
    }.get(screen, "历史回放（SSE）")
    return (
        f"{label} · 北京时间 {t:%Y-%m-%d %H:%M} · 当日第 {t.hour * 4 + t.minute // 15 + 1}/96 帧。"
    )


def batch_plan(query, previous, frame, base):
    """Split a joint request while preserving the same issue, window and line set."""
    if base.refuse or base.prompt_reason == "unsupported_horizon":
        return None
    q = re.sub(r"(?<=\d)\s*[/／]\s*(?=FDR-)", "、", normalize_question(query), flags=re.I)
    lines = list(dict.fromkeys(s.upper() for s in LINE.findall(q)))
    pending = previous.get("batch_lines")
    if pending and not lines and not re.search("查询|实况|全域|措施|历史|落雷|风险|报告", q):
        lines = pending
        if previous.get("batch_measures"):
            q += " 检索措施"
    elif len(lines) < 2 or "报告" not in q:
        return None
    if re.search(r"FDR|MOCK", LINE.sub(" ", q), re.I):
        return Plan({}, [], "请核对每条线路的完整编号。")
    unknown = sorted(set(lines) - set(observations().lines))
    if unknown:
        return Plan({}, [], "台账中没有找到" + "、".join(unknown) + "，请核对线路编号。")
    q = LINE.sub(" ", q)
    measures = "措施" in q
    text = re.sub("风险|对比|检索|措施|比较|落雷|实况|线路|分别|报告", " ", q)
    if pending and previous.get("pending_lookback") and not re.search("前|回看", text):
        text = "起报前" + text.strip()
    prior = {
        k: v
        for k, v in previous.items()
        if k
        in ("time", "product", "head", "observation_minutes", "intent", "issue_day", "batch_lines")
    }
    recipe = make_plan("全网预警报告 " + text, prior, frame)
    if recipe.prompt and recipe.context.get("issue_clock"):
        recipe.prompt = (
            f"要对比{'、'.join(lines)}，请确认 {recipe.context['issue_clock']} 是哪一天的起报时刻？"
        )
    if recipe.prompt:
        if recipe.context.get("intent") == "report":
            recipe.context.update(batch_lines=lines, batch_measures=measures)
        return recipe
    if recipe.refuse or not recipe.steps or recipe.steps[-1][0] != "build_report":
        return recipe
    ctx = recipe.context
    stamp = ctx["time"]
    try:
        start = parse_time(stamp) + timedelta(minutes=ctx["observation_minutes"])
    except (OverflowError, ToolInputError):
        return Plan({}, [], "起报时间或回看时长越界，请核对日期与时段。")
    if not recipe.steps[-1][1].get("forecast"):
        return Plan(ctx, [CAP], refuse="多线路研判需要已发布的预测产品和预测时段，请核对当前能力。")
    steps = [CAP]
    # Explicit per-line histories, then a verified full ranking inside the report.
    for line in lines:
        steps.append(
            ("query_lightning", dict(start_time=start.isoformat(), end_time=stamp, line_id=line))
        )
    # The full network report already includes risk-level-specific library entries.
    # Fetch the same-version ranking separately to verify the selected comparison.
    steps.append(
        ("rank_risk_lines", dict(time=stamp, forecast=recipe.steps[-1][1]["forecast"], top_n=20))
    )
    steps.append(("build_report", dict(recipe.steps[-1][1], top_n=ctx.get("result_limit", 20))))
    return Plan(ctx, steps, action="batch_report", targets=tuple(lines))


def comparison(plan, evidence):
    data = evidence[-1]["data"]
    ranks = {
        i["line_id"]: i
        for i in next(e["data"]["rank"] for e in evidence if e["tool"] == "rank_risk_lines")
    }
    strikes = {e["data"]["line_id"]: e["data"] for e in evidence if e["tool"] == "query_lightning"}
    if not all(line in strikes and line in ranks for line in plan.targets):
        raise DataError("未取得全部线路的同窗证据，无法比较。")
    first = strikes[plan.targets[0]]
    rows = [
        "### 所选线路对比",
        f"实况为北京时间 {first['start_time'][:16].replace('T', ' ')} 至 {first['end_time'][:16].replace('T', ' ')}。预测风险采用下方报告的同一产品和有效窗。",
        "",
        "|线路|实况落雷（次）|风险分|等级|暴露杆塔 / 总数|",
        "|---|---:|---:|---|---:|",
    ]
    for line in plan.targets:
        r = ranks[line]
        rows.append(
            f"|{line}|{strikes[line]['total_strokes']}|{r['risk_score']:.4f}|{r['risk_level']}|{r['exposed_towers']}/{r['tower_count']}|"
        )
    measures = [e for e in data["evidence"] if e["tool"] == "search_measures"]
    if measures:
        rows.extend(["", "### 措施库检索"])
        for level in dict.fromkeys(ranks[line]["risk_level"] for line in plan.targets):
            for e in measures:
                if e["query"].get("risk_level") == level:
                    for item in e["data"]["items"]:
                        rows.append(
                            f"- {level}色 · {item['measure_id']} {item['measure_text']}〔{item['citation']}〕"
                        )
    rows.extend(["", "以下为全网报告，下载文件为全网范围。", ""])
    return "\n".join(rows) + "\n"
