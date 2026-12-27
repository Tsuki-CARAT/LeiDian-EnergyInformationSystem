"""Build model card and standalone defense notes from the frozen course evidence."""

import base64
import csv
import hashlib
import html
import json
import statistics
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results"
LOCAL = ROOT / "local_outputs"
FROZEN = ROOT / "experiments/issue10/frozen"
NAMES = {"1h_24": "1h×24", "3h_8": "3h×8", "1h_3h": "1h & 3h"}
PARTS = {"train": "训练", "validation": "验证", "test": "测试"}
METHODS = {"raw": "原始", "platt": "Platt", "temperature": "温度缩放", "isotonic": "保序回归"}


def read(p):
    require(p.is_file(), f"缺少交付文件 {p.name}")
    try:
        return json.loads(p.read_bytes())
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"交付文件损坏 {p.name}") from exc


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(path):
    require(path.is_file(), f"缺少交付文件 {path.name}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def table(headers, rows):
    return [
        "|" + "|".join(headers) + "|",
        "|" + "|".join(["---"] * len(headers)) + "|",
        *["|" + "|".join(map(str, row)) + "|" for row in rows],
        "",
    ]


def check_metrics(lock, metrics):
    identity = dict(lock)
    key = identity.pop("freeze_id")
    encoded = json.dumps(
        identity, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    require(hashlib.sha256(encoded).hexdigest() == key == metrics["freeze_id"], "冻结标识变化")
    require(
        all(metrics[k] == lock[k] for k in ("split", "source", "domain", "versions")),
        "切分或输入版本变化",
    )
    require(set(metrics["splits"]) == set(PARTS), "分段不完整")
    require(set(lock["products"]) == set(NAMES), "产品不完整")
    checks = 0
    for line, spec in lock["products"].items():
        groups = {}
        scan_path = FROZEN / f"{line}_validation.tsv"
        require(
            hashlib.sha256(scan_path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            == spec["scan_sha256"],
            "验证扫描表摘要不符",
        )
        with scan_path.open(encoding="utf8") as file:
            for row in csv.DictReader(file, delimiter="\t"):
                groups.setdefault((int(row["head"]), row["method"]), []).append(row)
        require(len(spec["heads"]) == {"1h_24": 24, "3h_8": 8, "1h_3h": 2}[line], "预测头数量变化")
        for part in PARTS:
            item = metrics["splits"][part][line]
            require(
                spec["version"] == item["version"] and spec["method"] == item["method"],
                "版本或推荐方法错位",
            )
            for h, f in zip(item["heads"], spec["heads"], strict=True):
                require(h["head"] == f["head"] and h["window"] == f["window"], "窗口错位")
                for m in METHODS:
                    row = h["methods"][m]
                    p = row["point"]
                    cut = f["methods"][m]["threshold"]
                    require(p["threshold"] == cut, "阈值不符")
                    if part == "validation":
                        scan = groups[h["head"], m]
                        best = min(scan, key=lambda x: (-float(x["CSI"]), float(x["threshold"])))
                        require(
                            len(scan) == 99
                            and sorted(float(r["threshold"]) for r in scan)
                            == [v / 100 for v in range(1, 100)]
                            and sum(r["selected"] == "1" for r in scan) == 1
                            and all(int(r["tp"]) + int(r["fp"]) == int(r["alerts"]) for r in scan)
                            and float(best["threshold"]) == cut
                            and all(int(best[k]) == p[k] for k in ("tp", "fp", "fn", "tn"))
                            and best["selected"] == "1",
                            "未用验证最优阈值",
                        )
                    t, u, w, z = (p[k] for k in ("tp", "fp", "fn", "tn"))
                    require(
                        t + u + w + z == 4615 * lock["split"]["leakage_safe_start_counts"][part],
                        "样本数不符",
                    )
                    for k, num, den in [
                        ("CSI", t, t + u + w),
                        ("POD", t, t + w),
                        ("FAR", u, t + u),
                        ("precision", t, t + u),
                        ("HSS", 2 * (t * z - u * w), (t + w) * (w + z) + (t + u) * (u + z)),
                    ]:
                        require(p[k] == (num / den if den else None), "混淆矩阵错误 " + k)
                    require(
                        row["n"] == t + u + w + z
                        and row["positives"] == t + w
                        and p["alerts"] == t + u
                        and row["prevalence"] == (t + w) / row["n"],
                        "样本数不符",
                    )
                    require(
                        len(row["bins"]) == 10 and sum(b["n"] for b in row["bins"]) == row["n"],
                        "分箱样本数不符",
                    )
                    ece = (
                        sum(b["n"] * abs(b["mean"] - b["frequency"]) for b in row["bins"] if b["n"])
                        / row["n"]
                    )
                    require(abs(ece - row["ece"]) < 1e-10, "分箱校准误差不符")
                    rate = f["train_rate"]
                    benchmark = ((t + w) * (1 - rate) ** 2 + (u + z) * rate**2) / row["n"]
                    require(
                        abs(benchmark - row["rate_brier"]) < 1e-10
                        and abs(1 - row["brier"] / benchmark - row["bss"]) < 1e-10,
                        "固定训练基率或 BSS 不符",
                    )
                    checks += 1
            for m in METHODS:
                for k, value in item["summary"][m].items():
                    rows = [h["methods"][m] for h in item["heads"]]
                    values = [r[k] if k in r else r["point"][k] for r in rows]
                    require(
                        (value is None and None in values)
                        or (None not in values and abs(statistics.mean(values) - value) < 1e-10),
                        "宏平均不一致 " + k,
                    )
    return checks


def audit(lock):
    from verify_issue11 import OUT as exports
    from verify_issue11 import verify

    verify()
    entries = read(exports / "index.json")["entries"]
    totals = Counter(e["identity"]["product"] for e in entries)
    repeat = read(LOCAL / "issue10_final_v1/repeat_audit.json")
    require(
        repeat["freeze_id"] == lock["freeze_id"]
        and repeat["seed"] == lock["seed"]
        and not repeat["test_evaluated"],
        "复训记录与终评冲突",
    )
    records = {}
    for line, item in lock["products"].items():
        weight = ROOT / item["component"]["weights"]
        rec = read(weight.with_name("run.json"))
        check = repeat["products"][line]
        require(
            sha(weight) == rec["sha256"] == item["component"]["sha256"] == check["frozen_sha256"],
            "模型摘要不匹配",
        )
        require(
            rec["chosen"] == item["epoch"] == check["chosen"]
            and rec["epochs"] == check["epochs"] == len(rec["curve"])
            and check["model_version"] == item["version"],
            "模型训练记录不符",
        )
        require(
            check["repeat_sha256"] == check["frozen_sha256"]
            and check["same_epoch"]
            and check["max_abs_difference"] == check["validation_max_difference"] == 0,
            "复训结果不一致，请保留差异记录并核对环境",
        )
        records[line] = dict(
            epochs=rec["epochs"],
            best=rec["chosen"],
            version=item["version"],
            frames=totals[line],
            curve=rec["curve"],
            repeat=check,
        )
    return records


def plot(records):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 3, figsize=(12, 3.5), layout="constrained")
    for ax, (line, name) in zip(axes, NAMES.items(), strict=True):
        data = records[line]
        steps = [x["epoch"] for x in data["curve"]]
        for field, color in [("train", "#076764"), ("validation", "#bd542e")]:
            ax.plot(
                steps, [x[field] for x in data["curve"]], marker="o", ms=3, color=color, label=field
            )
        ax.axvline(data["best"], ls="--", color="#697a8f", label="selected")
        ax.set_title(name + "   /   epoch " + str(data["best"]), loc="left", weight="bold")
        ax.set_xlabel("Epoch")
        ax.grid(axis="y", alpha=0.2)
        ax.spines[["right", "top"]].set_visible(False)
    axes[0].set_ylabel("Objective")
    axes[-1].legend(frameon=False, fontsize=8)
    fig.savefig(OUT / "frozen_curves.png", dpi=155)
    plt.close(fig)


def build(lock, metrics, records, quality):
    rows = [
        "# 模型卡 · 三种雷电预报产品",
        "",
        "某地区电网 10 kV 线路脱敏样本（2026）。用于格点雷电风险对比与线路巡检教学。"
        "同一小时或三小时应比较对应预测头，不能用短临均值为全天预报排名。",
        "",
        "## 正式版本与评测",
        "",
        f"冻结标识 `{lock['freeze_id']}`。模型与校准版本以 [#10 冻结清单](../experiments/issue10/frozen/manifest.json) 为准。"
        "只读取已发布的 [metrics.json](metrics.json)，不按测试段分数重新选型。",
        "",
    ]
    display = []
    for line, name in NAMES.items():
        spec = lock["products"][line]
        for part, label in PARTS.items():
            r = metrics["splits"][part][line]["summary"][spec["method"]]
            display.append(
                [
                    name,
                    label,
                    METHODS[spec["method"]],
                    f"{r['prevalence']:.3%}",
                    *[f"{r[k]:.2%}" for k in ("CSI", "POD", "FAR", "precision")],
                    *[f"{r[k]:.6f}" for k in ("HSS", "ap", "brier", "ece")],
                    f"{r['bss']:.2%}",
                ]
            )
    rows += table(
        "产品 数据段 方法 正例率 CSI↑ POD↑ FAR↓ 精确率↑ HSS↑ AP↑ Brier↓ ECE↓ BSS↑".split(), display
    )
    rows += [
        "每个头在全域分别计算后等权平均。AP 为阶梯式 PR 面积，ECE 取十个等宽箱。分母为零时指标及对应宏平均留空。"
        "训练与验证为回顾性结果。每个时段只使用该头冻结的一个阈值，判定含等号。",
        "",
        "CSI 同时计入漏报与空报。POD 表示实际有雷格中命中的比例，FAR 表示告警格中无雷的比例，精确率等于 1 − FAR。"
        "HSS 衡量超过随机一致性的程度，AP 衡量风险排序，Brier 衡量概率均方误差，ECE 衡量分箱校准偏差。"
        "BSS 逐头按 1 − Brier / 固定训练基率的 Brier 计算，正值表示优于该基准。正例率只描述样本构成。",
        "",
        "验证期较静稳，测试期事件率升高，精确率随基率变化。两个全天模型的 Platt 在测试段降低了空报率，也降低了检出率，Brier 和 ECE 均变差。"
        "短临保序回归改善了概率误差，但空报率变化很小。保序变换会合并分数。参见[各方案对比及可靠性图](eval_report.md)。",
        "",
        "## 数据、标签与可用时间",
        "",
        "CSV v2 的八表经 #6 重建为 issue6-v2。虚拟北京时间 2026 年 6 月，15 min 一帧，西南原点，"
        "65×71 个 2 km 格，cell_id = row × 71 + col。仅入格回击计数。以起报 t 为原点，窗口左闭右开，"
        "累计次数大于 0 即有雷。全天两线分别为连续 24 个 4 帧窗口和 8 个 12 帧窗口。双头为 [0,4) 和 [0,12)。",
        "",
    ]
    s = lock["split"]
    rows += table(
        ["数据段", "原始半开区间", "有效起报半开区间", "有效起报数", "每头格点样本"],
        [
            [
                label,
                str(s["raw_boundaries_half_open"][part])[:-1] + ")",
                str(s["leakage_safe_start_ranges_half_open"][part])[:-1] + ")",
                n,
                f"{n * 4615:,}",
            ]
            for part, label in PARTS.items()
            for n in [s["leakage_safe_start_counts"][part]]
        ],
    )
    rows += [
        "2,880 帧中末 14 帧未分配。候选起报 2,784 个，需有 24 帧已知历史及同一段内完整的 96 帧标签。"
        "三段按时间隔离。禁止未来观测、标签和测试统计量进入特征。",
        "",
        f"气象五要素全域缺测率 {quality['eda']['weather']['overall']:.4%}。上一完整小时观测按训练预热期均值填补，保留五列缺失标志。"
        "首小时覆盖仅作海陆代理。四个连续快照各只用当时已知信息，历史不足时复制首个有效快照。"
        "前八列先 log1p，再用训练段均值和标准差缩放。3h×8 与双头在标准化后把列 9–18 置零。",
        "",
    ]
    rows += table(
        ["列", "字段", "来源", "时间或定义"],
        [[f["index"], f["name"], f["source"], f["window"]] for f in lock["features"]],
    )
    rows += [
        "## 训练及复验",
        "",
        "从讲解中的 Swin-V2 与局部 MoE 出发，适配 2 km 网格和 25 通道。"
        "采用 4×2×2 时空嵌入、相邻块合并、两层四头窗口注意力（6×6，第二层移位 3 格），"
        "第二块使用四专家全算后 top-2 加权。PixelShuffle 还原至原域。三线独立优化，不共享权重。",
        "",
        "固定种子 2026，AdamW 学习率 0.001、权重衰减 0.01，批量 16，梯度范数上限 1。"
        "上限 12 轮，验证总损失最低者入选，并列取早，连续 4 轮未累计改善超过 0.0001 则停止。"
        "损失为加权 BCE 加 0.01 倍路由均衡项和 0.1 倍两项条件 Smooth L1 之和。"
        "仅有雷格监督 log1p 次数及最大绝对电流，expm1 还原为次、kA。条件回归不提供极性或无条件总量。",
        "",
        "- 1h×24 的 both 用分散组批、负正比四次方根权重和 7、17、33 格多尺度上下文。",
        "- 3h×8 的 balance 用负正比平方根权重。按头将每帧分类损失乘 (1 + 有雷格数 / 32)⁻¹ᐟ²，再归一至训练均值 1。",
        "- 短临 prior 用负正比平方根权重和因果空间偏置。每帧活跃格均分权重，加 200 帧平滑，比例截断到 [0.15,6] 后取对数，验证和测试在 sigmoid 前加训练末冻结偏置。",
        "",
    ]
    rows += table(
        [
            "产品",
            "版本",
            "参数量",
            "最佳轮 / 实跑",
            "原训练秒数",
            "峰值 MiB",
            "复训参数张量数",
            "最大绝对差",
            "权重摘要相同",
            "导出数",
        ],
        [
            [
                name,
                r["version"],
                item["parameters"],
                f"{r['best']} / {r['epochs']}",
                f"{r['curve'][-1]['seconds']:.2f}",
                f"{max(x['peak_mib'] for x in r['curve']):.1f}",
                r["repeat"]["tensors"],
                r["repeat"]["max_abs_difference"],
                "是" if r["repeat"]["repeat_sha256"] == r["repeat"]["frozen_sha256"] else "否",
                r["frames"],
            ]
            for k, name in NAMES.items()
            for r, item in [(records[k], lock["products"][k])]
        ],
    )
    rows += [
        "![冻结模型训练曲线](frozen_curves.png)",
        "",
        "虚线为选中轮。不同产品的损失权重不同，只在同一产品内读曲线。下游按版本、起报、头号和参数摘要核对。"
        "训练环境为 "
        + "、".join(f"{k} {v}" for k, v in metrics["versions"].items())
        + "，"
        + metrics["device"]
        + "。"
        "数据工程环境另用 "
        + "、".join(f"{k} {v}" for k, v in quality["machine"]["versions"].items())
        + "。",
        "",
        "## 单变量实验与模型选择",
        "",
        "基准为 #8 架构的 GPU 重跑，固定 4 轮、批量 16、同一数据和切分。dense 仅替换专家层，log 仅压缩八列长尾输入。"
        "先逐头等权，再对 2026、2027 报均值及最小至最大范围。此表为未校准验证结果，耗时含目标构建与训练。",
        "",
    ]
    ablation = read(OUT / "ablation_summary.json")["rows"]
    ab = []
    for line, name in NAMES.items():
        for case in ("base", "dense", "log"):
            group = [r for r in ablation if r["product"] == line and r["variant"] == case]
            require(sorted(x["seed"] for x in group) == [2026, 2027], "消融缺种子")
            values = [x["CSI"] for x in group]
            ab.append(
                [
                    name,
                    case,
                    f"{statistics.mean(values):.3%}",
                    f"{min(values):.3%}–{max(values):.3%}",
                    *[
                        f"{statistics.mean(x[k] for x in group):.5f}"
                        for k in ("POD", "FAR", "HSS", "brier", "ECE_10_bins")
                    ],
                    group[0]["parameters"],
                    f"{statistics.mean(x['seconds'] for x in group):.2f}",
                ]
            )
    rows += table("产品 方案 CSI 范围 POD FAR HSS Brier ECE 参数 平均秒数".split(), ab)
    rows += [
        "log 在三条线上提高双种子均值。仅两个种子不足以推断统计显著性。"
        "后续 #25 比较损失、采样、历史长度和特征消融，#28 进一步比较组批、强雷暴降权和空间偏置。"
        "这些组合不能作单变量因果解释。3h×8 四模型融合整段表现较好，但后段检出率下降，故保留单模型。"
        "详见[消融记录](ablation.md)、[误报实验](issue25/report.md)及[迁移复验](../experiments/far_reduction/README.md)。",
        "",
        "## 校准决策和逐头阈值",
        "",
        "在验证前 120 个起报拟合，间隔 95 帧，后 119 个起报按平均 Brier、ECE 顺序比较原始、温度、Platt 和保序回归。"
        "模型选轮已使用整段验证，迁移诊断存在乐观偏差。选定后全验证段重拟合，逐头逐方法扫描 0.01 至 0.99，步长 0.01，以 CSI 最大、并列较小阈值冻结。"
        "下表按头号从 1 开始排列。正类权重用于训练损失，阈值用于校准后的告警决策。完整 136 套决策见冻结清单。",
        "",
    ]
    rows += table(
        ["产品", "头号", "有效窗口（小时）", "正类权重", "校准", "告警阈值"],
        [
            [
                label,
                h["head"],
                f"[{h['window'][0] // 4}, {h['window'][1] // 4})",
                f"{weight:.4f}",
                METHODS[spec["method"]],
                f"{h['methods'][spec['method']]['threshold']:.2f}",
            ]
            for line, label in NAMES.items()
            for spec in [lock["products"][line]]
            for h, weight in zip(spec["heads"], spec["pos_weight"], strict=True)
        ],
    )
    rows += [
        "## 从混淆矩阵复算同窗指标",
        "",
        "从 lightning_points_202606.csv 的入格事件经 01_data_check.py 重建 15 min 次数场，"
        "由 issue10_final.py 按头重建实况，与 #10 固定决策对照。以下为测试起报全域同窗结果，CSI = TP / (TP + FP + FN)。",
        "",
    ]
    sample = []
    for line, idx in (("1h_24", 0), ("1h_3h", 0), ("3h_8", 0), ("1h_3h", 1)):
        label = NAMES[line]
        item = metrics["splits"]["test"][line]
        h = item["heads"][idx]
        p = h["methods"][item["method"]]["point"]
        sample.append(
            [
                label,
                f"0–{h['window'][1] // 4} h",
                p["threshold"],
                p["tp"],
                p["fp"],
                p["fn"],
                p["tn"],
                f"{p['CSI']:.4%}",
            ]
        )
    rows += table("产品 窗口 阈值 TP FP FN TN CSI".split(), sample)
    rows += [
        "仅单月、单区域，窗口重叠，存在大量空报及分布迁移。仅 23 条故障，不能推断跳闸概率。"
        "2 km 场不能定位单塔。无红橙告警时命中率没有定义。官方对照材料未随 CSV 提供。"
        "详见[损失扩展](loss_extension.md)、[线路诊断](line_hits.md)、[实验与验收索引](delivery.md)。"
    ]
    return "\n".join(rows) + "\n", ab, display, sample


def offline(ab, display, sample, lock):
    def grid(head, rows):
        def tr(values, tag):
            return (
                "<tr>" + "".join(f"<{tag}>{html.escape(str(x))}</{tag}>" for x in values) + "</tr>"
            )

        return "<table>" + tr(head.split(), "th") + "".join(tr(r, "td") for r in rows) + "</table>"

    def pic(name):
        uri = base64.b64encode((ROOT / name).read_bytes()).decode()
        return '<img alt="实验图" src="data:image/png;base64,' + uri + '">'

    test = [r[:1] + r[2:] for r in display if r[1] == "测试"]
    sections = [
        (
            "01　研究设计",
            "先确认模型在预测什么",
            "<p>每 15 分钟起报，覆盖 65 × 71 个 2 km 格点。用相同的格点场分别预测未来 24 个逐小时窗口、8 个三小时窗口，以及未来 1 小时和 3 小时。窗口内至少一次落雷记作正例。</p>"
            + pic("figures/eda/labels.png")
            + "<aside>训练、验证、测试分别有 1,887、334、336 个有效起报。相邻起报共享未来窗口，随机切分会让同一雷暴同时出现在训练与评估中。</aside>",
        ),
        (
            "02　训练过程",
            "如何适配课程参考架构",
            "<p>把时空窗口与四专家 top-2 路由用于 25 通道、四快照输入。三条线各自优化，主任务输出概率，辅助头只在有雷格学习次数与峰值电流。虚线对应验证损失最低的轮次。</p>"
            + pic("results/frozen_curves.png")
            + "<aside>逐小时模型增加多尺度上下文并分散组批，三小时模型降低强雷暴对损失的支配，短临模型引入只使用历史数据的空间偏置。三条线均按 2026 种子独立复训。</aside>",
        ),
        (
            "03　单变量消融",
            "压缩长尾输入后，三线平均 CSI 均提高",
            "<p>验证集对照。base 为 Swin-MoE，dense 仅改成普通 FFN，log 仅对前八列取 log1p。每组 4 轮，2026 与 2027 两个种子配对。</p>"
            + grid(
                "产品 变化 CSI 双种子范围 POD FAR Brier 参数 秒",
                [[*r[:6], r[7], *r[9:]] for r in ab],
            )
            + "<aside>普通 FFN 减少参数，但精确率和检出率仍需一起看。两次复验只描述波动范围，无法证明统计显著。后续组合实验单独报告。</aside>",
        ),
        (
            "04　冻结终评",
            "校准改善概率误差的效果因产品而异",
            "<p>只在验证集拟合校准器和选择阈值。下表按头等权汇总冻结测试结果。短临保序回归降低了 Brier 和 ECE，两个全天产品的 Platt 结果则有所退化。</p>"
            + grid("产品 校准 正例率 CSI↑ POD↑ FAR↓ 精确率↑ HSS↑ AP↑ Brier↓ ECE↓ BSS↑", test)
            + "<p>BSS 以各头固定训练基率为参照。空报率仍然较高，不能直接用于实网预警。</p>"
            + "<h3>把相同时效放在一起看</h3>"
            + grid("产品 窗口 阈值 TP FP FN TN CSI", sample)
            + "<aside>把全天 24 个头与短临 2 个头的平均值直接排名，会混入预测时效差异。比较同窗时，全天首头在未来 1 小时 CSI 更高，短临在未来 3 小时 CSI 更高。</aside>",
        ),
        (
            "05　诊断与限制",
            "如何读可靠性图",
            "<p>对角线代表预测概率与实际频率相等。结合下排样本量看各箱偏差，特别留意高概率、低样本量的区间。</p>"
            + pic("figures/calibration/test.png")
            + "<aside>校准器在静稳验证期拟合。测试段基率上升后，不用测试结果倒选校准器。单调变换通常保留排序，保序回归产生并列时 AP 可变化。</aside>",
        ),
        (
            "06　验收与答辩",
            "从模型指标回到线路巡检",
            "<h3>为什么降低空报率不一定减少误报？</h3><p>FAR 的分母是所有告警，增加检出也可能降低该比例。比较巡检工作量时要同时看误报数、漏报数和检出下限。</p>"
            "<h3>蓝色是否意味着安全？</h3><p>线路分数取全塔均值并乘电压和历史系数。当前验证期没有红橙线路告警，命中率无定义。格点有雷仍可能对应蓝色线路。只能用于线路走廊巡检排序。</p>"
            "<h3>如何查证？</h3><p>八表校验后按 30 个日分区重建次数及峰值，用 34 个预测头核对标签。冻结模型编号与导出样例一致。模拟样例仅用于边界测试，官方校验材料、集群和大屏验收另列。</p>"
            "<aside>证据文件包括 results/model_card.md、metrics.json、line_hits.json 和 experiments/issue10/frozen/manifest.json。冻结标识 "
            + lock["freeze_id"]
            + "</aside>",
        ),
    ]
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>雷电风险预测｜模型答辩</title><style>
*{box-sizing:border-box}body{background:#e8efef;color:#132d3e;margin:0;font:17px/1.65 'Microsoft YaHei',sans-serif}
section{background:white;margin:28px auto;max-width:1220px;padding:3.6%;border-top:6px solid #0b7774;overflow-x:auto}
header,footer{color:#086861;font-size:14px;font-weight:bold;letter-spacing:1px}h1{font-size:clamp(24px,3vw,38px);line-height:1.3;margin:.45em 0}
h3{margin-bottom:0}p{margin:.4em 0 1em}img{display:block;max-width:100%;max-height:51vh;margin:8px auto}
aside{border-left:4px solid #b94d2e;background:#f8f4ee;padding:12px 18px;margin:18px 0;overflow-wrap:anywhere}
table{width:100%;font-size:15px;border-collapse:collapse;white-space:nowrap;font-variant-numeric:tabular-nums}
td,th{padding:7px;text-align:right;border-bottom:1px solid #d3e1df}th{background:#12445a;color:white}
td:first-child,th:first-child{text-align:left}tr:nth-child(odd){background:#f3f8f7}footer{font-weight:400;color:#526978}
@page{size:A4 landscape;margin:9mm}@media print{body{background:white;font-size:12pt}section{margin:0;padding:3mm;break-after:page;overflow:visible}section:last-child{break-after:auto}img{max-height:95mm}h1{font-size:22pt}table{font-size:10pt}td,th{padding:4px}th{background:white;color:#12445a}}
</style><body>"""
    for number, title, body in sections:
        page += f"<section><header>雷电风险预测　/　{number}</header><h1>{title}</h1>{body}<footer>某地区电网 10 kV 线路脱敏样本（2026）　·　CSV v2　·　仅供课程实验</footer></section>"
    return page + "</body></html>"


def loss_report(lock, data):
    require(
        data["freeze_id"] == lock["freeze_id"] and data["test_evaluated"] is False,
        "扩展实验版本异常",
    )
    probe = data["causal"]
    require(
        probe["future_weight"] == probe["prefix_change"] == 0 and probe["row_error"] < 1e-6,
        "因果检查不通过",
    )
    lines = [
        "# 损失函数对照与因果检查",
        "",
        "某地区电网 10 kV 线路脱敏样本（2026）。仅使用 CSV v2 原训练和验证段，未重开测试集。"
        "这是冻结后的探索，不能据此替换正式模型。分头阈值、样本数及两次独立记录见[实验数据](loss_extension.json)。",
        "",
        "## 比较条件",
        "",
        "固定三线各自已训练的网络，每个格点取事件 logit、条件次数与峰值的两个对数输出、窗口起点偏移帧数 / 96。"
        "仅训练一层 16 单元 SiLU 隐层及输出层。使用训练内预测，未做折外预测，存在过拟合风险。"
        "同一产品和任务内固定样本与批次顺序，每种方法使用 2026、2027 两个种子，AdamW 学习率 0.005、权重衰减 0.01、批量 8192、梯度裁剪 2，"
        f"固定 {data['epochs']} 轮。参数和平均秒数只计新增网络及训练，CUDA 同步计时，不含提取输入和验证。",
        "",
        "分类每线按种子 2026 从训练起报、头、格组合等概率无放回抽样。"
        "weighted 为负正比平方根，Focal 的正类权重 0.75、γ=2，Tversky 和 Dice 为 BCE 加 0.2 倍辅助项，"
        "两者的误报与漏报权重依次为 0.7/0.3 和 0.5/0.5。验证全域逐头扫描 0.01 至 0.99，步长 0.01，"
        "取 CSI 最大时的最小阈值，各头等权后跨种子求均值及极差区间。未做二次校准。无定义记为 —。",
        "",
        "次数使用全部有雷格，峰值还要求绝对电流大于零。L1 指 log1p 后的 Smooth L1。"
        "DFL 在线性相邻分箱间分配权重，输出分箱期望。NB 用次数减一的负二项分布，Gamma 预测正电流幅值。"
        "分布参数化需要改变末层宽度，不能把差异完全归因于损失。回归按所有头的正样本合并评估，单位为次和 kA。"
        "回归头不参与告警，分类及概率指标不随回归头变化，正式值见[模型卡](model_card.md)。",
        "",
    ]
    for line, name in NAMES.items():
        block = data["products"][line]
        records = block["rows"]
        require(len(records) == 20, "损失实验记录不全")
        sections = []
        leaders = []
        for target, cases in [
            ("event", ("bce", "weighted", "focal", "tversky", "dice")),
            ("count", ("L1", "DFL", "NB")),
            ("peak", ("L1", "Gamma")),
        ]:
            event = target == "event"
            key = "CSI" if event else "mae"
            rows = []
            scores = {}
            for case in cases:
                group = [r for r in records if r["target"] == target and r["loss"] == case]
                require(sorted(r["seed"] for r in group) == [2026, 2027], "损失实验缺种子")
                first = group[0]
                require(
                    all(r["n"] == first["n"] and r["params"] == first["params"] for r in group),
                    "样本或参数不一致",
                )
                if event:
                    require(
                        all(len(r["heads"]) == len(lock["products"][line]["heads"]) for r in group),
                        "预测头不全",
                    )

                def avg(field, items=group):
                    vals = [r[field] for r in items]
                    return None if None in vals else statistics.mean(vals)

                vals = [r[key] for r in group]
                scores[case] = avg(key)
                fmt = ".4%" if event else ".4f"
                row = [
                    case,
                    format(avg(key), fmt),
                    format(min(vals), fmt) + "–" + format(max(vals), fmt),
                ]
                for field in ("POD", "FAR", "HSS", "brier", "ece") if event else ("rmse",):
                    value = avg(field)
                    row.append("—" if value is None else f"{value:.5f}")
                rows.append(row + [first["params"], f"{avg('seconds'):.3f}"])
            leaders.append((max if event else min)(scores, key=scores.get))
            if event:
                sections += [
                    f"分类训练 {first['n']:,} 条，其中正例 {block['train_positive']:,} 条，正类权重 {block['positive_weight']:.4f}。",
                    "",
                ]
                sections += table("方案 CSI 范围 POD FAR HSS Brier ECE 参数 秒".split(), rows)
            else:
                sections += [
                    ("次数" if target == "count" else "峰值")
                    + f"训练 {first['n']:,} 条，验证 {first['val_n']:,} 条。",
                    "",
                ]
                sections += table("方案 MAE 范围 RMSE 参数 秒".split(), rows)
        lines += [
            "## " + name,
            "",
            f"验证 CSI 均值最高的是 {leaders[0]}，次数和峰值 MAE 均值最低的分别是 {leaders[1]}、{leaders[2]}。",
            "",
        ] + sections
    lines += [
        "## 能得出什么结论",
        "",
        "分类只替换损失时需同时核对空报与漏报，不能只按最高 CSI 判断。条件均值对长尾敏感，降低平均绝对误差也未必降低均方根误差。"
        "两个种子与一个月样本不足以证明泛化收益。这里没有重训骨干网络或验证分布预测区间覆盖率。",
        "",
        f"独立结构检查使用两层四头 Transformer Encoder，长度 24、维度 16，注意力行和最大偏差 {probe['row_error']:.3g}，"
        f"未来位置最大权重 {probe['future_weight']:.3g}，后 12 步输入加 100 后前 12 步最大差 {probe['prefix_change']:.3g}。"
        "此项为合成输入单元验证。正式网络的窗口、合并和路由检查见[基线](baseline.md)。",
        "",
        "冻结标识 `" + data["freeze_id"] + "`。运行方法见[交付清单](delivery.md)。",
    ]
    return "\n".join(lines) + "\n"


def main():
    lock = read(FROZEN / "manifest.json")
    metrics = read(OUT / "metrics.json")
    quality = read(OUT / "data_quality.json")
    n = check_metrics(lock, metrics)
    records = audit(lock)
    plot(records)
    card, ab, display, sample = build(lock, metrics, records, quality)
    standalone = offline(ab, display, sample, lock)
    for name, content in [
        ("model_card.md", card),
        ("loss_extension.md", loss_report(lock, read(OUT / "loss_extension.json"))),
        ("defense.html", standalone),
        (
            "delivery_check.json",
            json.dumps(
                dict(freeze_id=lock["freeze_id"], decisions=n, training=records),
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        ),
    ]:
        (OUT / name).write_text(content, encoding="utf8", newline="\n")
    print("已核对", n, "项决策及三线权重，生成模型卡和离线答辩材料。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"交付核查未通过，请核对原始记录与冻结版本。{exc}") from exc
