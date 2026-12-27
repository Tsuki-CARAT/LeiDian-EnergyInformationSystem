"""Recompute #9 report from validation summaries. No model or raw inputs required for plotting."""
import argparse
import hashlib
import json
from math import isclose, isfinite
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / "local_outputs"
PRODUCTS = {"1h_24": "1h×24", "3h_8": "3h×8", "1h_3h": "1h&3h"}
NHEADS = dict(zip(PRODUCTS, (24, 8, 2)))
VARIANTS = ("base", "dense", "log")
CHANGES = {"base": "参考基线", "dense": "普通 FFN", "log": "8 列 log1p"}
SEEDS = (2026, 2027)
KEYS = ("CSI", "POD", "FAR", "HSS", "brier", "ECE_10_bins")
FIELDS = (*KEYS, "parameters", "seconds", "peak_cuda_mib")


def check(condition, label):
    if not condition:
        raise ValueError(label)


def digest(path):
    content = path.read_bytes()
    if path.suffix == ".md":
        # The preregistered plan was hashed on Windows with CRLF.
        content = content.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return hashlib.sha256(content).hexdigest()


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+"\n", encoding="utf8")


def collect(prefix):
    check(prefix.isidentifier(), "运行名非法")
    fixed, rows, normal = {}, [], {}
    for variant in VARIANTS:
        for seed in SEEDS:
            name = f"{prefix}_{variant}_{seed}"
            folder = LOCAL/name
            run = load(folder/"manifest.json")
            cfg = run["config"]
            check(cfg["seed"] == seed and cfg["variant"] == variant and cfg["run"] == name, name)
            check(cfg["ranges"] == {"train": [24, 1911], "validation": [2006, 2340]}
                  and not cfg["test_evaluated"] and not cfg["smoke"], "切分或运行模式不符")
            check(cfg["plan_sha256"] == digest(ROOT/"results/experiment_plan.md"), "预案已改变")
            controls = {k: v for k, v in cfg.items() if k not in ("seed", "variant", "run", "normalization")}
            fixed = fixed or controls
            check(controls == fixed, "实验条件不一致")
            normal.setdefault(variant, cfg["normalization"])
            check(normal[variant] == cfg["normalization"], "标准化随种子变化")
            for product, n in NHEADS.items():
                rec = run["products"][product]
                check(rec["reload_verified"] and rec["sha256"] == digest(folder/rec["weights"]), "模型校验失败")
                curve = rec["curve"]
                check(len(curve) == 4 and min(curve, key=lambda e: e["validation"])["epoch"] == rec["epoch"],
                      "轮次或权重选择错误")
                for e in curve:
                    load_share = e["routing"]
                    check(load_share == [] if variant == "dense" else
                          len(load_share) == 4 and isclose(sum(load_share), 1., abs_tol=1e-5), "专家负载不符")
                heads = rec["validation"]
                check(len(heads) == n, "预测头数量错误")
                for i, h in enumerate(heads, 1):
                    check(h["samples"] == 334*4615 == sum(h[k] for k in ("tp", "fp", "tn", "fn"))
                          and h["head"] == i and all(isfinite(h[k]) for k in KEYS), "评测域不一致")
                    check(isclose(h["CSI"], h["tp"]/max(h["tp"]+h["fp"]+h["fn"], 1)), "CSI 回算失败")
                row = {k: rec[k] for k in ("version", "sha256", "epoch", "curve", "parameters",
                                          "seconds", "peak_cuda_mib")}
                row.update({k: mean(h[k] for h in heads) for k in KEYS})
                row.update(variant=variant, product=product, seed=seed,
                           thresholds=[round(h["threshold"], 2) for h in heads])
                rows.append(row)
    check(normal["base"] == normal["dense"], "网络消融改变了输入")
    for k in ("mean", "std"):
        check(normal["base"][k][8:] == normal["log"][k][8:], "特征消融改变了其他通道")
    return dict(prefix=prefix, fixed=fixed, rows=rows, probe=run["proof"])


def paired(data, product, variant):
    group = [r for r in data["rows"] if r["product"] == product and r["variant"] == variant]
    check([r["seed"] for r in group] == list(SEEDS), "随机种子不成对")
    return group


def average(group, key="CSI"):
    return mean(r[key] for r in group)


def select(data):
    selected = {}
    for product in PRODUCTS:
        winner = max(VARIANTS, key=lambda v: average(paired(data, product, v)))
        rows = paired(data, product, winner)
        pick = rows[0]
        selected[product] = dict(variant=winner, mean_csi=average(rows), seed=pick["seed"],
                                 run=f"{data['prefix']}_{winner}_{pick['seed']}", epoch=pick["epoch"],
                                 version=pick["version"], sha256=pick["sha256"], weights=product+".pt",
                                 validation_thresholds=pick["thresholds"])
    return selected


def plot(data, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    colors = ("#1b4e93", "#c05421", "#008477")
    fig, panels = plt.subplots(2, 3, figsize=(12, 6.2), sharex=True, sharey="row")
    for col, (product, title) in enumerate(PRODUCTS.items()):
        panels[0, col].set_title(title, fontsize=13, weight="bold", pad=10)
        for row, field in enumerate(("train", "validation")):
            ax = panels[row, col]
            for v, color in zip(VARIANTS, colors):
                for run, ls in zip(paired(data, product, v), ("-", "--")):
                    ax.plot(range(1, 5), [e[field] for e in run["curve"]], ls=ls,
                            color=color, marker="o", markersize=3.5, linewidth=1.7)
            ax.grid(axis="y", color="#dfe5ea")
            for side in ("top", "right", "left"):
                ax.spines[side].set_visible(False)
            ax.set_xticks([1, 2, 3, 4])
            if not col:
                ax.set_ylabel(("Training loss", "Validation loss")[row])
            if row:
                ax.set_xlabel("Epoch")
    lines = [Line2D([0], [0], color=c, lw=2.5) for c in colors]
    lines += [Line2D([0], [0], color="#475568", ls=ls) for ls in ("-", "--")]
    fig.legend(lines, ["Swin-MoE", "Dense FFN", "Log1p", "Seed 2026", "Seed 2027"],
               loc="upper center", ncol=5, frameon=False)
    fig.tight_layout(rect=(0, 0, 1, .925), w_pad=2.5, h_pad=2)
    fig.savefig(path, dpi=160, facecolor="white")
    plt.close(fig)


def table(cols, rows):
    return ["| " + " | ".join(cols) + " |", "| " + " | ".join(["---"]*len(cols)) + " |",
            *["| " + " | ".join(map(str, row)) + " |" for row in rows], ""]


def render(data, folder):
    folder.mkdir(exist_ok=True, parents=True)
    plot(data, folder/"training_curves.png")
    cfg, proof = data["fixed"], data["probe"]
    selected = select(data)
    save(folder/"ablation_summary.json", data)
    save(folder/"selected_models.json", dict(source=cfg, products=selected))
    lines = ["# 三条产品线的单变量消融实验", "",
             "某地区电网 10 kV 线路脱敏样本（2026）。下文只报告验证结果。候选权重留给 #10 校准和终评，测试集保持封存。",
             "", "## 进入校准的候选模型", "",
             "各线以双种子平均 CSI 最大者胜出，同分依次保留 base、dense、log。按预案固定使用种子 2026 的权重。"
             "下表差值为入选方案减 GPU 基线，均为绝对值。", ""]
    winners = []
    for p, title in PRODUCTS.items():
        w = selected[p]
        ref = average(paired(data, p, "base"))
        winners.append([title, w["variant"], f"{w['mean_csi']:.6f}", f"{w['mean_csi']-ref:+.6f}",
                        w["epoch"], w["version"]])
    lines += table(["产品线", "方案", "平均 CSI", "ΔCSI", "轮次", "版本"], winners)
    for p, title in PRODUCTS.items():
        w = selected[p]["variant"]
        selected_runs = paired(data, p, w)
        ref_runs = paired(data, p, "base")
        lines.append(f"- {title} 选用 {w}。相对基线，POD 变化 "
                     f"{average(selected_runs,'POD')-average(ref_runs,'POD'):+.5f}，"
                     f"Brier 变化 {average(selected_runs,'brier')-average(ref_runs,'brier'):+.5f}，"
                     f"ECE 变化 {average(selected_runs,'ECE_10_bins')-average(ref_runs,'ECE_10_bins'):+.5f}。"
                     f"验证空报率为 {average(selected_runs,'FAR'):.2%}。")
    lines += ["", "POD 越高越好，Brier、ECE 和空报率越低越好。CSI 提高不能直接说明概率估计更准确。"
              "高空报率限制了实际预警用途，需在 #10 比较校准前后表现。", ""]
    lines.extend(["[完整权重索引与验证阈值](selected_models.json) 中的 run 对应本地 local_outputs 子目录。"
                  "权重由版本号及完整 SHA-256 标识。阈值按头编号顺序排列，尚未校准。", "",
                  "## 研究问题与固定条件", "",
                  "基线沿用 #8 的紧凑 Swin-V2。dense 检验精简专家是否改善泛化，log 在标准化前对历史次数、最大绝对电流、方形和圆盘邻域次数共 8 列取 ln(1+x)，检验压缩长尾的作用。"
                  "后两项均与 base 配对，不叠加。", "",
                  f"固定条件 A 采用 {cfg['source']['pipeline']}，25 列、4 快照，训练 1,887 帧 [24,1911)，"
                  "验证 334 帧 [2006,2340)，全域 65×71。每个头评测 1,541,410 个起报格点。"
                  "标准化和负正比平方根权重仅用训练段。AdamW 学习率 0.001、权重衰减 0.01、批量 16、"
                  "梯度上限 1，每次 4 轮。损失为加权 BCE、0.1 倍条件回归项及有专家时 0.01 倍的路由均衡项。",
                  "", "逐线按最低验证总损失选择轮次，同分取最早轮。逐头在验证段按 0.01 至 0.99、间隔 0.01 扫描最大 CSI，"
                  "同分取较低阈值。六项指标对各头等权平均，ECE 为 10 等宽箱。"
                  "完整特征与标签哈希、逐次阈值和损失曲线见 [运行摘要](ablation_summary.json)。",
                  "", "## 逐次结果", "",
                  f"Python {cfg['python']}，PyTorch {cfg['torch']}，CUDA {cfg['cuda']}，{cfg['device']}。"
                  "计时范围从目标构建到最后一轮验证，包括保存最佳权重，不含预处理及最后的指标汇总和导出。"
                  "显存为峰值张量分配量。首轮可能含 GPU 预热开销。", ""])
    for p, title in PRODUCTS.items():
        lines += [f"### {title}", ""]
        rows, ranges, differences = [], [], []
        baseline = paired(data, p, "base")
        for v in VARIANTS:
            group = paired(data, p, v)
            for r in group:
                rows.append([v, CHANGES[v], "A", r["seed"], r["epoch"], *[f"{r[k]:.5f}" for k in KEYS],
                             r["parameters"], f"{r['seconds']:.2f}", f"{r['peak_cuda_mib']:.1f}"])
            for k in FIELDS:
                values = [r[k] for r in group]
                fmt = ".6f" if k in KEYS else ".2f"
                ranges.append([v, k, format(mean(values), fmt), format(min(values), fmt), format(max(values), fmt)])
            if v != "base":
                diff = [r["CSI"]-b["CSI"] for r, b in zip(group, baseline)]
                tag = "两次提高" if min(diff)>0 else "两次下降" if max(diff)<0 else "未一致提高或下降"
                differences.append(f"- {v} 的配对 CSI 变化为 {diff[0]:+.6f}、{diff[1]:+.6f}，{tag}。"
                                   f"平均 FAR 变化 {average(group,'FAR')-average(baseline,'FAR'):+.5f}，"
                                   f"平均 Brier 变化 {average(group,'brier')-average(baseline,'brier'):+.5f}。")
        lines += differences + [""]
        lines += table(["组","唯一变化","固定","种子","轮","CSI","POD","FAR","HSS","Brier","ECE","参数","秒","MiB"], rows)
        lines += ["<details><summary>双种子均值与波动范围</summary>", ""]
        lines += table(["方案","指标","均值","最小","最大"], ranges)
        lines += ["</details>", ""]
    lines += ["## 训练过程与结构核验", "", "![三线训练和验证损失](training_curves.png)", "",
              "实线为 2026，虚线为 2027。普通 FFN 没有路由损失，跨组评价以验证 CSI 为准。"
              "只复验两个种子，范围无法代表跨月份不确定性。静稳验证期正类稀少，不能据此判断实际告警效果。",
              "", f"窗口探针按通道在末的布局，从 {proof['input']} 合并为 {proof['merged']}，"
              f"移位后为 {proof['shifted']}，切分为 {proof['windows']}。反向拼接恢复原值，跨界注意力已屏蔽。"
              f"四专家每个 token 选两名，最大归一化误差 {proof['gate_error']:.3g}，"
              f"仅辅助损失反传时路由权重梯度范数 {proof['aux_grad_norm']:.6g}。",
              "", "已执行 Swin 和 MoE 验证。独立因果 Transformer、分类损失对照及 DFL、NB、Gamma 回归对照未执行。"
              "次数与峰值电流仍沿用 #8 的真实事件条件回归，保持其他因素不变。", "",
              "## 复现", "", "从仓库根目录按 model_training/README.md 配置 GPU 依赖并生成 issue6_v2。"
              "运行 scripts/03_train_experiment.py、scripts/ablation_report.py 或使用 notebooks/02_predict_eval.ipynb。"
              "本地权重、概率帧及张量均不提交。"]
    (folder/"ablation.md").write_text("\n".join(lines)+"\n", encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prefix", default="issue9")
    parser.add_argument("--out", type=Path, default=ROOT/"results")
    parser.add_argument("--summary", type=Path, help="从已提交摘要重绘，无需本地模型")
    args = parser.parse_args()
    render(load(args.summary) if args.summary else collect(args.prefix), args.out)
