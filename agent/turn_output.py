"""Public, evidence-backed projections for the desk. Raw versions remain in trace."""

from datetime import timedelta

from agent import local_forecasts
from agent.data_provider import (
    STEP,
    DataError,
    ToolInputError,
    align,
    observations,
    parse_time,
    usage_note,
)
from agent.durations import duration_label
from agent.evidence import PREDICTIONS
from agent.observation_requests import calendar_question


def forecast_label(data):
    stage = "冻结预测" if data["stage"] == "frozen" else "验证预览"
    origin = parse_time(data["frame_time"])
    start, end = (parse_time(data[key]) for key in ("valid_start", "valid_end"))
    return (
        f"{stage} · {data['product']} 第 {data['head']} 头 · 北京时间 {origin:%Y-%m-%d %H:%M} 起报，"
        f"[{start:%Y-%m-%d %H:%M}, {end:%Y-%m-%d %H:%M})，模型阈值约 {data['threshold']:.2%}。"
    )


def compact_answer(evidence, sections):
    if evidence[-1]["tool"] == "build_report":
        return evidence[-1]["data"]["markdown"]
    field = next((e["data"] for e in evidence if e["tool"] in PREDICTIONS), None)
    parts = []
    for i, item in enumerate(evidence, 1):
        summary = item["summary"]
        data = item["data"]
        if item["tool"] in PREDICTIONS:
            summary = summary.removeprefix(data["frame_time"] + " ")
        if (
            item["tool"] == "get_data_capabilities"
            and data.get("forecast_ranges")
            and not data["forecast_errors"]
        ):
            choices = "、".join(
                f"{name}（{len(heads)} 个预测头）"
                for name, heads in data["available_heads"].items()
            )
            spans = sorted({(r["start"], r["end_exclusive"]) for r in data["forecast_ranges"]})
            times = "、".join(
                f"{a[:16].replace('T', ' ')} 至 {b[:16].replace('T', ' ')}" for a, b in spans
            )
            summary = (
                f"可用产品有 {choices}。起报时段（北京时间，不含截止时刻）为 {times}。"
                f"历史实况从 {data['time']['start'][:16]} 至 {data['time']['end_exclusive'][:16]}。"
                + "支持"
                + "、".join(data["supported"])
                + "。不支持"
                + "、".join(data["unsupported"])
                + "。"
            )
        parts.append((f"[E{i}] " if sections else "") + summary)
    if field:
        parts.append(forecast_label(field))
    notes = dict.fromkeys(
        note
        for item in evidence
        for note in item["caveats"]
        if note != usage_note() and not note.startswith(("冻结版本 ·", "验证预览 ·"))
    )
    return "\n".join([*parts, *notes])


def analysis(plan, data, memory):
    """Join a freshly verified full ranking to prior same-frame observation evidence."""
    rows = data["rank"]
    scores = {r["line_id"]: r for r in rows}
    if not set(plan.targets) <= scores.keys():
        raise DataError("同版排行未覆盖所选线路，不能完成比较。")
    selected = [scores[line] for line in plan.targets]
    if plan.action == "explain":
        other = next((row for row in rows if row["line_id"] != plan.targets[0]), None)
        if other:
            selected.append(other)
    counts = {
        k: dict(start_time=start, end_time=end, total_strokes=n, sources=list(sources))
        for k, start, end, n, sources in memory.strikes
    }
    table = []
    for row in selected:
        line = row["line_id"]
        ranking = 1 + sum(r["risk_score"] > row["risk_score"] for r in rows)
        table.append(dict(row, position=ranking, observation=counts.get(line)))
    view = dict(
        kind=plan.action,
        rows=table,
        evidence_step=1,
        frame_time=data["frame_time"],
        product=data["product"],
        head=data["head"],
        valid_start=data["valid_start"],
        valid_end=data["valid_end"],
        sidecar_sha256=data["sidecar_sha256"],
    )
    lines = []
    if plan.action == "explain":
        a = table[0]
        lead = (
            "并列首位"
            if a["position"] == 1 and len(table) > 1 and table[1]["position"] == 1
            else f"第 {a['position']} 名"
        )
        lines.append(
            f"{a['line_id']} 在本次同窗排行中为{lead}。风险分按全部杆塔所在格点的平均概率 × 电压系数 × 历史故障系数计算。"
        )
        for row in table:
            f = row["factors"]
            lines.append(
                f"{row['line_id']}：{row['tower_prob_mean']:.4%} × {f['voltage_factor']:.3g} × {f['history_factor']:.3g} ≈ {row['risk_score']:.4f}（{f['voltage_kv']:g} kV，历史故障 {f['historical_fault_count']} 次）。"
            )
        lines.append("电压系数按电压除以 10 kV 计算，每次历史故障增加 4% 权重，最多计 5 次。")
        if len(table) > 1:
            b = table[1]
            differences = []
            for key, label in (
                ("tower_prob_mean", "杆塔平均概率"),
                ("voltage_factor", "电压系数"),
                ("history_factor", "历史故障系数"),
            ):
                x, y = (r[key] if key in r else r["factors"][key] for r in (a, b))
                differences.append(label + ("更高" if x > y else "更低" if x < y else "相同"))
            lines.append(
                f"与 {b['line_id']} 相比，{a['line_id']} 的"
                + "、".join(differences)
                + "。这是评分依据，不能据此判断实际雷击成因。"
            )
    else:
        if plan.action == "compare":
            a, b = table
            delta = a["risk_score"] - b["risk_score"]
            view["score_delta"] = delta
            lines.append(
                f"{a['line_id']} 与 {b['line_id']} 的风险分相同。"
                if not delta
                else f"{a['line_id']} 比 {b['line_id']} 的风险分{'高' if delta > 0 else '低'} {abs(delta):.4f}（按未取整值计算）。"
            )
        lines.extend(
            [
                "|线路|名次|风险分|等级|暴露/总基数|走廊落雷|实况时段（北京时间）|",
                "|---|---:|---:|---|---:|---:|---|",
            ]
        )
        for r in table:
            actual = r["observation"]
            value = "未查询|—"
            if actual:
                a, b = (parse_time(actual[k]) for k in ("start_time", "end_time"))
                value = f"{actual['total_strokes']} 次|{a:%m-%d %H:%M} 至 {b:%m-%d %H:%M}"
            lines.append(
                f"|{r['line_id']}|{r['position']}|{r['risk_score']:.4f}|{r['risk_level']}|{r['exposed_towers']}/{r['tower_count']}|{value}|"
            )
    lines.append(forecast_label(data))
    lines.append("依据本轮同版线路排行 [E1]。风险分不是跳闸概率。")
    if any(r["observation"] for r in table):
        lines.append("走廊实况采用本对话中各线路已核验的统计时段。")
    return view, "\n".join(lines)


def describe_slots(form, context):
    """Ask about the unresolved part of this request and explain what was retained."""
    fields = form["missing"]
    intent = context.get("intent")
    label = {
        "line": "线路风险",
        "joint": "联合研判",
        "rank": "全网线路风险排行",
        "report": "预警报告",
        "adaptive_line": "线路风险",
        "grid": "格点概率",
        "lightning": "实况落雷",
    }.get(intent, "查询")
    line = context.get("line_id")
    day = context.get("issue_day")
    stamp = context.get("time")
    reason = form["reason"]
    details = []
    if context.get("pending_scope") in ("area", "both"):
        details.append("全域" + ("及线路走廊" if context["pending_scope"] == "both" else ""))
    if context.get("batch_lines"):
        details.append("、".join(context["batch_lines"]))
    if context.get("pending_check"):
        label = "全域同窗校验"
    if line:
        details.append(line + (" 走廊" if intent == "lightning" else ""))
    if context.get("cell_id") is not None:
        details.append(f"格点 {context['cell_id']}")
    if day:
        details.append(day)
    if stamp and "time" not in fields:
        details.append(stamp[:16].replace("T", " "))
    if context.get("observation_windows"):
        for row in context["observation_windows"]:
            name = row.get("line_id") or ("走廊" if row.get("needs_line") else "全域")
            minutes = row.get("minutes")
            if minutes:
                details.append(
                    name + (" 往前" if minutes < 0 else " ") + duration_label(abs(minutes))
                )
    elif minutes := context.get("observation_minutes"):
        details.append(("回看" if minutes < 0 else "统计") + duration_label(abs(minutes)))
    elif intent == "lightning" and context.get("end_time"):
        details.append("截至 " + context["end_time"][:16].replace("T", " "))
    if context.get("head") and "forecast" not in fields:
        details.append(
            ("未来1小时" if context["head"] == 1 else "未来3小时")
            if context.get("product") == "1h_3h"
            else f"{context.get('product')} 第 {context['head']} 头"
        )
    if reason in (
        "report_scope",
        "compare_scope",
        "shift_time",
        "confirm_metric",
        "unsupported_horizon",
        "unaligned",
        "batch_date",
        "no_frame",
        "bad_time",
    ):
        question = form["prompt"]
    elif "line_id" in fields:
        question = {
            "lightning": "要统计哪条线路走廊的落雷？",
            "grid": "要查看哪条线路走廊的格点概率？",
            "joint": "要对哪条线路进行联合研判？",
            "report": "要为哪条线路生成预警报告？",
        }.get(intent, "要研判哪条线路的风险？")
    elif "time" in fields:
        if intent == "lightning":
            role = "截止" if form.get("observation_range", {}).get("time_role") == "end" else "开始"
            question = f"{label}的{role}时间是何时？"
            if not context.get("observation_minutes") and not context.get("end_time"):
                subject = (line + " 走廊") if line else "全域"
                if context.get("pending_scope") == "both":
                    subject = "全域和" + (line or "线路") + " 走廊"
                question = f"{subject}要统计哪个时段的落雷？"
                details.append("可填写起止时间，或开始时间和时长")
        elif form.get("time_unavailable"):
            question = f"{stamp or '原时刻'} 没有匹配的预测数据，{label}改用哪个起报时刻？"
        else:
            question = (
                f"{label}选用 {day} 的哪个起报时刻？" if day else f"{label}从哪一天、几点起报？"
            )
    else:
        question = f"{label}要查看哪个预测时段？"
    if "time" in fields and "line_id" in fields:
        details.append("还需确认" + ("实况时间" if intent == "lightning" else "起报时间"))
    if "forecast" in fields and len(fields) > 1:
        details.append("还需选择预测时段")
    if "line_id" in fields:
        hint = (
            "输入线路编号，例如 " + form["line_ids"][0]
            if form.get("line_ids")
            else "输入完整线路编号"
        )
    elif "time" in fields:
        hint = "输入时刻，例如 18:15" if day else "输入日期和时间，例如 2026-06-23 18:15"
    else:
        hint = "输入预测时段或产品，例如未来 3 小时"
    reference = context.get("suggested_time")
    if context.get("issue_clock") and fields[0] == "time":
        hint = "已保留时分，只需输入日期，例如 2026年6月23日"
    if reference and fields[0] == "time" and not day and not stamp:
        question = f"{label}从哪一天、几点起报？"
        details.append(f"若仍查 {reference[:10]}，只需回复具体时刻。换一天请写明日期和时间。")
        hint = "例如“早上八点”或“6月24日早上八点”"
        if any(
            parse_time(r["start"]) <= parse_time(reference) < parse_time(r["end_exclusive"])
            for r in form.get("forecast_ranges", [])
        ):
            form["options"] = [dict(label="沿用上次起报时间", detail=reference, value=reference)]
    form.update(question=question, detail="　·　".join(dict.fromkeys(details)), hint=hint)
    return form


def clarification(plan, context, message):
    """No fabricated dates or auto-selected line. Ranges are half-open in Beijing time."""
    if plan.prompt_reason == "clock_date":
        return dict(
            kind="rephrase",
            reason="clock_date",
            question=message,
            prompt=message,
            missing=[],
            hint="只需填写日期，例如 2026-06-15",
        )
    if plan.prompt_reason in ("duration", "lookback", "cutoff"):
        lookback = plan.prompt_reason == "lookback"
        backward = lookback or plan.prompt_reason == "cutoff"
        try:
            anchor = parse_time(context["time"])
        except (ToolInputError, KeyError):
            return dict(
                kind="rephrase",
                reason="bad_time",
                question="请核对日期和时刻。",
                prompt=message,
                missing=[],
            )
        if lookback:
            anchor = align(anchor)
        src = observations()
        choices = []
        for hours in () if context.get("end_day") else (1, 3, 6):
            if not src.start <= anchor <= src.end:
                break
            bound = anchor + timedelta(hours=-hours if backward else hours)
            if src.start <= min(bound, anchor) < max(bound, anchor) <= src.end:
                choices.append(
                    dict(
                        label=("回看" if backward else "") + f"{hours} 小时",
                        detail=("从 " if backward else "截至 ") + bound.strftime("%m-%d %H:%M"),
                        value=("起报前" if lookback else "") + f"{hours}小时",
                    )
                )
        detail = f"开始时间 {anchor:%Y-%m-%d %H:%M}（北京时间）" if "开始" not in message else ""
        if backward and not lookback:
            detail = (
                f"{context.get('line_id') or '全域'}　·　截止 {anchor:%Y-%m-%d %H:%M}（北京时间）"
            )
        if lookback:
            detail = (
                f"{context.get('line_id') or '全域'}　·　起报 {anchor:%Y-%m-%d %H:%M}（北京时间）"
            )
            if context.get("valid_start") and context.get("valid_end") and context.get("head"):
                a, b = (parse_time(context[k]) for k in ("valid_start", "valid_end"))
                detail += f"　·　预测时段 {a:%m-%d %H:%M} 至 {b:%m-%d %H:%M}"
        return dict(
            kind="choice",
            reason=plan.prompt_reason,
            prompt=message,
            question=message,
            missing=[],
            requires_confirmation=True,
            timezone="Asia/Shanghai",
            detail=detail or "北京时间，可选择时长或直接填写结束时间。",
            options=choices,
            hint="输入截止时刻，例如早上6点或24:00"
            if context.get("end_day")
            else "输入回看时长，例如 2 小时或 90 分钟"
            if backward
            else "输入时长或截止时刻，例如 2 天、到次日早上 6 点、到当天 24:00",
        )
    if plan.prompt_reason == "edit_day":
        edit = context["pending_edit"]
        row = context["observation_windows"][edit["index"]]
        a, b = parse_time(row["time"]), parse_time(row["end_time"])
        options = []
        for day in dict.fromkeys([a.date(), (b - timedelta(microseconds=1)).date()]):
            if parse_time(f"{day} {edit['value']}") > a:
                options.append(dict(label=f"{day} {edit['value']}", value=str(day)))
        return dict(
            kind="choice",
            reason="edit_day",
            prompt=message,
            question=message,
            detail=f"原时段 {a:%Y-%m-%d %H:%M} 至 {b:%Y-%m-%d %H:%M}，保留原起点。",
            options=options,
            missing=[],
            requires_confirmation=True,
            timezone="Asia/Shanghai",
            hint="填写截止日期，或直接输入新的截止日期和时刻",
        )
    if plan.prompt_reason == "edit_scope":
        options = []
        for i, row in enumerate(context["observation_windows"], 1):
            a, b = parse_time(row["time"]), parse_time(row["end_time"])
            options.append(
                dict(
                    label=(row.get("line_id") + " 走廊" if row.get("line_id") else "全域"),
                    detail=f"{a:%m-%d %H:%M} – {b:%m-%d %H:%M}",
                    value=f"第{i}项",
                )
            )
        return dict(
            kind="choice",
            reason="edit_scope",
            prompt=message,
            question=message,
            options=options,
            missing=[],
            requires_confirmation=True,
            timezone="Asia/Shanghai",
            hint="输入线路编号或全域，也可点击对应时段",
        )
    if plan.prompt_reason == "calendar_scope":
        rows = context["observation_windows"]
        questions = []
        for i, row in enumerate(rows):
            if row.get("calendar_day"):
                # A skipped scope must never become the target of the next reply.
                remaining = [r for j, r in enumerate(rows) if j >= i or not r.get("calendar_day")]
                questions.append(
                    dict(
                        key=f"window:{i}",
                        label=(row.get("line_id") or ("走廊" if row.get("needs_line") else "全域"))
                        + " "
                        + row["calendar_day"]
                        + " 的时段",
                        **calendar_question(remaining, explain=plan.action == "explain_time"),
                    )
                )
        return dict(
            kind="choice",
            reason="calendar_scope",
            prompt=message,
            missing=[],
            requires_confirmation=True,
            timezone="Asia/Shanghai",
            questions=questions,
            **{k: questions[0][k] for k in ("question", "detail", "hint", "options")},
        )
    intent = plan.context.get("intent")
    fields = list(plan.missing)
    span = context.get("observation_minutes", -60 if context.get("pending_previous_hour") else 0)
    length = timedelta(minutes=abs(span))
    forecast = intent in ("line", "joint", "grid", "rank", "report", "adaptive_line")
    if (
        (
            intent in ("line", "joint", "adaptive_line")
            or plan.context.get("pending_scope") in ("line", "both")
        )
        and not context.get("line_id")
        and "line_id" not in fields
    ):
        fields.append("line_id")
    if (forecast or intent == "lightning") and not context.get("time") and "time" not in fields:
        fields.append("time")
    if forecast and (
        not context.get("product")
        or not context.get("head")
        or plan.prompt_reason == "confirm_metric"
    ):
        fields.append("forecast")
    payload = dict(
        kind="slots" if fields else "rephrase",
        prompt=message,
        reason=plan.prompt_reason or plan.action or ("missing_fields" if fields else "rephrase"),
        missing=fields,
        known={
            k: v
            for k, v in context.items()
            if k in ("intent", "line_id", "time", "product", "head", "cell_id") and v is not None
        },
        requires_confirmation=True,
        timezone="Asia/Shanghai",
    )
    if plan.prompt_reason == "bad_time":
        payload["time_unavailable"] = True
    if not fields:
        payload["requires_confirmation"] = False
        payload["question"] = message
        if payload["reason"] == "unknown":
            payload.update(
                question="你想查历史落雷、研判线路风险，还是生成预警报告？",
                options=[
                    dict(label=label, value=value)
                    for label, value in [
                        ("查全域实况落雷", "查询全域实况落雷"),
                        ("研判线路风险", "研判线路风险"),
                        ("生成预警报告", "生成雷电预警报告"),
                    ]
                ],
            )
        return payload
    src = observations()
    # Round only the picker bounds. Tool queries retain their exact minute durations.
    first_end = align(src.start + length + STEP - timedelta(microseconds=1))
    if plan.action == "shift_time":
        payload["known"]["previous_time"] = payload["known"].pop("time")
    if plan.action == "compare_scope":
        payload["known"]["reference_line_id"] = payload["known"].pop("line_id")
    if "line_id" in fields:
        payload["line_ids"] = list(plan.targets) or sorted(src.lines)
        payload["line_source"] = {"report_scope": "conversation", "compare_scope": "ledger"}.get(
            plan.action, "ranking" if plan.targets else "ledger"
        )
    if forecast and ("time" in fields or "forecast" in fields):
        ranges, errors = local_forecasts.validated_ranges()
        options = []
        for r in ranges if not errors else []:
            if context.get("product") and context["product"] != r["product"]:
                continue
            if context.get("head") and context["head"] != r["head"]:
                continue
            option = {k: r[k] for k in ("start", "end_exclusive", "stage", "product", "head")}
            option["step_minutes"] = 15
            if intent in ("report", "joint"):
                option["start"] = max(first_end, parse_time(option["start"])).isoformat()
            if parse_time(option["start"]) < parse_time(option["end_exclusive"]):
                options.append(option)
        payload["forecast_ranges"] = options
        if errors:
            payload["unavailable"] = errors
        try:
            when = parse_time(context["time"]) if context.get("time") else None
        except ToolInputError:
            when = None
        if (
            "time" not in fields
            and context.get("time")
            and not any(
                when and parse_time(r["start"]) <= when < parse_time(r["end_exclusive"])
                for r in options
            )
        ):
            payload["time_unavailable"] = True
            fields.insert(0, "time")
            payload["known"].pop("time", None)
    elif intent == "lightning":
        previous_hour = span < 0
        spans = [row.get("minutes", 0) for row in context.get("observation_windows", [])] or [span]
        before = max(0, -min(spans))
        after = max(0, max(spans))
        earliest = align(src.start + timedelta(minutes=before) + STEP - timedelta(microseconds=1))
        latest = src.end - timedelta(minutes=max(after, 0 if previous_hour else 1))
        payload["observation_range"] = dict(
            start=earliest.isoformat(),
            end_exclusive=(align(latest) + STEP).isoformat(),
            step_minutes=15,
            time_role="end" if previous_hour else "start",
        )
    describe_slots(payload, context)
    if plan.prompt_reason == "unaligned" and context.get("requested_time"):
        anchor = align(parse_time(context["requested_time"]))
        payload["options"] = [
            dict(
                label=f"{stamp:%H:%M} 起报",
                detail=f"{stamp:%Y-%m-%d}",
                value=f"{stamp:%Y-%m-%d %H:%M}",
            )
            for stamp in (anchor, anchor + STEP)
            if any(
                parse_time(r["start"]) <= stamp < parse_time(r["end_exclusive"])
                for r in payload.get("forecast_ranges", [])
            )
        ]
    if len(fields) > 1:
        # Keep the combined confirmation API and also offer one question per field.
        labels = {
            "line_id": "线路编号",
            "time": "实况时间" if intent == "lightning" else "起报时间",
            "forecast": "预测时段",
        }
        questions = []
        for field in labels:
            if field not in fields:
                continue
            single = dict(payload, missing=[field])
            if questions:
                single["reason"] = "missing_fields"
            describe_slots(single, context)
            questions.append(
                dict(
                    key=field,
                    label=labels[field],
                    **{k: single[k] for k in ("question", "detail", "hint")},
                    **(
                        {"options": single["options"]}
                        if field == "time" and single.get("options")
                        else {}
                    ),
                )
            )
        payload["questions"] = questions
        if context.get("suggested_time"):
            # A skipped time question must not lend its options to the next slot.
            payload.pop("options", None)
    return payload
