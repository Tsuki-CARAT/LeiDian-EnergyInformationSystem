"""Task book 5.2. Diagnostic at the frozen line operating point, validation only."""

import json
from pathlib import Path

import numpy as np
from line_risk import inventory, rank

ROOT = Path(__file__).resolve().parents[1]


def diagnostic(p, truth, lines, per_line=None):
    """Count one alert per origin, head and line. The truth window is pre-aligned."""
    if p.shape != truth.shape or truth.dtype != bool or p.ndim != 2 or p.shape[1] != 4615:
        raise ValueError("告警与同窗标签未对齐")
    if not len(lines) or not len(p):
        raise ValueError("缺少线路或预测")
    by_id = {line.name: np.unique(line.cells) for line in lines}
    if per_line is None:
        per_line = {}
    stats = {level: [0, 0] for level in ("红", "橙")}
    for grid, obs in zip(p, truth, strict=True):
        for row in rank(grid.reshape(65, 71), lines):
            level = row["risk_level"]
            if level in stats:
                hit = obs[by_id[row["line_id"]]].any()
                stats[level][0] += 1
                stats[level][1] += int(hit)
                item = per_line.setdefault(row["line_id"], {key: [0, 0] for key in ("红", "橙")})
                item[level][0] += 1
                item[level][1] += int(hit)
    return stats


def summarize(heads):
    result = {}
    for level in ("红", "橙", "合计"):
        pairs = [pair for h in heads for k, pair in h.items() if k == level or level == "合计"]
        alarms, hits = map(sum, zip(*pairs, strict=True))
        result[level] = dict(
            alerts=alarms,
            hits=hits,
            misses=alarms - hits,
            hit_rate=hits / alarms if alarms else None,
        )
    return result


def run():
    import torch
    from issue10_calibration import apply
    from issue10_final import SCORES, STUDY, checked_split, predict, truth_for_head
    from issue10_freeze import INPUT, base, load_lock, verify_source
    from verify_storm import direct

    verify_source()
    lock, params = load_lock()
    metrics = base.read(SCORES)
    base.require(lock["freeze_id"] == metrics["freeze_id"] == STUDY, "终评版本不一致")
    lines = inventory(ROOT.parent / "02_原始数据")
    with np.load(INPUT / "origins.npz") as masks:
        a, b = checked_split("validation", masks["validation"])
    features, archive, source = base.load_inputs(INPUT)
    base.require(source == lock["source"], "输入版本不符")
    torch.backends.cudnn.deterministic = True
    torch.set_num_threads(24)
    results = {}
    rows = [
        "# 红橙线路告警命中诊断",
        "",
        "某地区电网 10 kV 线路脱敏样本（2026）。仅作教学诊断，不作业务验收。",
        "",
        f"验证起报 [{a},{b})，共 {b - a} 个起报，{len(lines)} 条线路。每条线路在每个起报、每个头只计一次。"
        "未平滑概率按全塔平均，乘电压和历史系数。红色 ≥ 0.50，橙色为 [0.35,0.50)。"
        "在该头的左闭右开有效窗口内，任一杆塔所在格发生落雷即命中。多塔同格、多次落雷不重复计数。"
        "相邻起报可能覆盖同一过程。",
        "",
        "|产品|等级|线路评测次数|告警|命中|未命中|命中率|",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    with archive:
        counts = archive["lightning_count"][: b + 95]
        for line, spec in lock["products"].items():
            probs = predict(features, lock, line, "validation", counts)
            packed = archive[base.PRODUCT_ARRAYS[line][0]]
            heads = []
            per_line = {
                item.name: {level: [0, 0] for level in ("红", "橙")}
                for item in lines
            }
            for i, (raw, h) in enumerate(zip(probs, spec["heads"], strict=True)):
                method = spec["method"]
                cfg = params["products"][line]["heads"][i]["methods"][method]
                p = apply(raw, method, cfg["params"])
                y = truth_for_head(packed[i], counts, a, b, h["window"])
                old = metrics["splits"]["validation"][line]["heads"][i]["methods"][method]
                base.require(direct(p, y, cfg["threshold"]) == old["point"], "未复现冻结验证结果")
                heads.append(diagnostic(p, y, lines, per_line))
            summary = summarize(heads)
            n = len(lines) * (b - a) * len(heads)
            per_line_evaluated = (b - a) * len(heads)
            line_summary = {
                line_id: {
                    level: dict(alerts=pair[0], hits=pair[1], misses=pair[0] - pair[1],
                                hit_rate=pair[1] / pair[0] if pair[0] else None,
                                evaluated=per_line_evaluated)
                    for level, pair in values.items()
                }
                for line_id, values in per_line.items()
            }
            results[line] = dict(
                version=spec["version"], method=method, evaluated=n, summary=summary,
                per_line=line_summary
            )
            for level, s in summary.items():
                rate = "无告警，无法计算" if not s["alerts"] else f"{s['hit_rate']:.2%}"
                rows.append(
                    f"|{line}|{level}|{n:,}|{s['alerts']}|{s['hits']}|{s['misses']}|{rate}|"
                )
            print(line, n, summary["合计"], flush=True)
    rows += [
        "",
        "## 按线路统计",
        "",
        "每条线路按对应产品全部验证起报与预测头累计。告警次数为命中率分母。无告警时命中率不定义。",
        "",
        "|产品|线路|等级|线路评测次数|告警|命中|未命中|命中率|",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for product, item in results.items():
        for line_id, levels in sorted(item["per_line"].items()):
            for level, stat in levels.items():
                rate = "无告警，无法计算" if stat["hit_rate"] is None else f"{stat['hit_rate']:.2%}"
                rows.append(
                    f"|{product}|{line_id}|{level}|{stat['evaluated']:,}|{stat['alerts']}|"
                    f"{stat['hits']}|{stat['misses']}|{rate}|"
                )
    rows += [
        "",
        "表中的评测次数是所有等级共用的候选总数。命中率分母只取对应等级的告警数。"
        "缺少告警时 JSON 记 null，不能据此推断零风险、百分之百安全或零命中率。"
        "格点为 2 km，不能定位单塔。",
        "",
        f"冻结标识 `{STUDY}`。复算入口为 `python model_training/scripts/line_hits.py`。"
        "参见[敏感性对照](line_risk_sensitivity.md)和[汇总数据](line_hits.json)。",
    ]
    out = ROOT / "results"
    data = dict(
        freeze_id=STUDY, split="validation", origins=[a, b], lines=len(lines), products=results
    )
    (out / "line_hits.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    (out / "line_hits.md").write_text("\n".join(rows) + "\n", encoding="utf8")


if __name__ == "__main__":
    try:
        run()
    except (OSError, ValueError, KeyError, RuntimeError) as exc:
        raise SystemExit(f"线路命中复算失败，不可沿用旧结果。{exc}") from exc
