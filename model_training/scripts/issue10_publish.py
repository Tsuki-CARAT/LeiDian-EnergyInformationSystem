"""Check all published aggregates and draw reliability diagrams from metrics.json alone."""
import csv
from datetime import datetime, timedelta

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from issue10_final import base, STUDY, SCORES, SPLITS, METHODS, summarize, code_hash
from issue10_freeze import LOCK, fingerprint
from precision_metrics import metrics
from issue10_report import NAMES, COLORS, tsv

FIG = base.ROOT/"figures/calibration"
REPORT = SCORES.with_name("eval_report.md")
DESC = {"raw":"原始", "temperature":"温度缩放", "platt":"Platt", "isotonic":"保序回归"}
SPLIT = {"train":"训练", "validation":"验证", "test":"测试"}


def check(data,lock):
    manifest = dict(lock)
    key = manifest.pop("freeze_id")
    base.require(key==fingerprint(manifest)==STUDY==data["freeze_id"], "冻结版本不一致")
    base.require(data["scorer"]==code_hash("issue10_final.py"), "终评脚本变化")
    for name in SPLITS:
        n = lock["split"]["leakage_safe_start_counts"][name]*4615
        for line in NAMES:
            r = data["splits"][name][line]
            entry = manifest["products"][line]
            base.require(r["version"]==entry["version"] and r["method"]==entry["method"], "版本错位")
            for head, cfg in zip(r["heads"],entry["heads"],strict=True):
                base.require(head["head"]==cfg["head"] and head["window"]==cfg["window"], "时效错位")
                truth = set()
                for m in METHODS:
                    s = head["methods"][m]
                    p = s["point"]
                    t,f,a,b = [p[k] for k in ("tp","fp","fn","tn")]
                    truth.add(t+a)
                    threshold = cfg["methods"][m]["threshold"]
                    base.require(metrics(t,f,a,b,threshold)==p and t+f+a+b==n==s["n"]
                                 and t+a==s["positives"] and (t+a)/n==s["prevalence"], "指标或阈值错位")
                    bins = s["bins"]
                    valid = [v for v in bins if v["n"]]
                    hits = sum(round(v["n"]*v["frequency"]) for v in valid)
                    ece = sum(v["n"]*abs(v["mean"]-v["frequency"]) for v in valid)/n
                    base.require(len(bins)==10 and sum(v["n"] for v in valid)==n and hits==t+a
                                 and abs(ece-s["ece"])<1e-12, "分箱与计数不符")
                base.require(len(truth)==1,"各校准方案标签不同")
            for m in METHODS:
                base.require(summarize([h["methods"][m] for h in r["heads"]])==r["summary"][m],
                             "汇总与逐头结果不符")


def pooled(result, m):
    groups = [h["methods"][m]["bins"] for h in result["heads"]]
    for i,bins in enumerate(zip(*groups,strict=True)):
        n = sum(b["n"] for b in bins)
        def avg(k):
            return sum(b["n"]*(b[k] or 0.) for b in bins)/n if n else None
        yield dict(bin=i,mean=avg("mean"),frequency=avg("frequency"),n=n)


def charts(data, out):
    out.mkdir(parents=True,exist_ok=True)
    rows = []
    for name,title in (("validation","Validation  /  fitted on this split"),
                       ("test","Test  /  fixed validation calibrators")):
        fig, axes = plt.subplots(2,3,figsize=(13,6.8),height_ratios=[2,1])
        for col,(line,label) in enumerate(NAMES.items()):
            ax,bx = axes[:,col]
            ax.plot([0,1],[0,1],"--",lw=1,color="#94a3b8")
            for j,m in enumerate(METHODS):
                bins = list(pooled(data["splits"][name][line],m))
                rows.extend(dict(split=name,line=line,method=m,**b) for b in bins)
                valid = [b for b in bins if b["n"]]
                ax.plot([b["mean"] for b in valid],[b["frequency"] for b in valid],"o-",
                        color=COLORS[j],label=m.capitalize(),lw=1.3,ms=4)
                bx.bar(np.arange(10)*.1+.02+.02*j,[b["n"] for b in bins],.019,color=COLORS[j])
            ax.set(title=label,xlim=(-.01,1.01),ylim=(-.02,1.02))
            bx.set(xlim=(0,1),yscale="log",ylim=(.8,1e8),xlabel="Forecast probability")
            for a in (ax,bx):
                a.grid(axis="y",alpha=.2)
                a.spines[["top","right"]].set_visible(False)
                a.set_axisbelow(True)
        axes[0,0].set_ylabel("Observed frequency")
        axes[1,0].set_ylabel("Samples per bin (log)")
        fig.suptitle(title+"   ·   pooled forecast heads",fontsize=15,y=.98)
        fig.legend(*axes[0,0].get_legend_handles_labels(),loc="upper center",ncol=4,
                   bbox_to_anchor=(.5,.945),frameon=False)
        fig.tight_layout(rect=(0,0,1,.9))
        fig.savefig(out/f"{name}.png",dpi=160)
        plt.close(fig)
    tsv(out/"pooled_bins.tsv",rows)
    with (out/"pooled_bins.tsv").open(encoding="utf8") as f:
        for a,b in zip(csv.DictReader(f,delimiter="\t"),rows,strict=True):
            base.require(all(a[k]==("" if v is None else str(v)) for k,v in b.items()), "图表分箱错误")


def time_at(t):
    return (datetime(2026,6,1)+timedelta(minutes=15*t)).strftime("%m-%d %H:%M")


def fmt(x, pct=False):
    if x is None:
        return "NA"
    return f"{x:.2%}" if pct else f"{x:.6f}"


def build(data,lock):
    rows = ["# 雷电风险预测终评 · Issue #10",
            "", "三条产品线独立评估。所有方法、每头阈值和校准参数在首次测试推理前锁定。"
            "下表沿用验证阶段推荐的方法。测试成绩仅用于报告，禁止据此调整模型、校准器或阈值。",
            "", "| 产品 | 冻结方法 | 测试 CSI | POD | FAR | 精确率 | HSS | AP | Brier | ECE |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for line,label in NAMES.items():
        item = data["splits"]["test"][line]
        r = item["summary"][item["method"]]
        cells = [fmt(r[k],i<4) for i,k in enumerate(("CSI","POD","FAR","precision","HSS","ap","brier","ece"))]
        rows.append("| "+" | ".join([label,DESC[item["method"]],*cells])+" |")
    rows += ["","## 怎样解读这次终评","",
             "测试段雷电活动明显强于静稳验证段。短临原始概率与冻结的保序回归在测试段的 CSI 四舍五入后相同，"
             "两者的空报率也接近。保序回归改善了短临的概率误差，但并未显著减少空报。"
             "两个全天产品的 Platt 在测试段都降低了空报率，同时检出率下降，Brier 和 ECE 均高于原始概率。"
             "这些差异保留在对照表中，交接方法仍由验证集确定。","",
             "按同一个有效窗口查看各产品，避免把 24 小时平均表现和短临平均表现直接排名。","",
             "| 窗口 | 来源 | 冻结阈值 | 测试 CSI | POD | FAR | TP | FP | FN |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for line,i in (("1h_24",0),("1h_3h",0),("3h_8",0),("1h_3h",1)):
        item = data["splits"]["test"][line]
        h = item["heads"][i]
        p = h["methods"][item["method"]]["point"]
        cells = [fmt(p[k],True) for k in ("CSI","POD","FAR")]
        rows.append("| "+" | ".join([f"0–{h['window'][1]//4} h",NAMES[line],f"{p['threshold']:.2f}",
                                      *cells,*(f"{p[k]:,}" for k in ("tp","fp","fn"))])+" |")
    rows += ["","## 时间、标签和评测域","",
             "某地区电网 10 kV 线路脱敏样本（2026），issue6-v2。虚拟时间从 6 月 1 日 00:00 起，"
             "每 15 分钟一帧。65×71 个 2 km 格点全域评测，原点在西南，格点号为 row × 71 + col。"
             "每个头按其未来窗口内至少一次落雷判正，逐格复算并核对打包标签。"
             "1h×24 为 24 个逐小时段，3h×8 为 8 个独立三小时段，双头为 0–1 h 和 0–3 h。"
             "重叠窗口会重复计入同一事件，格点计数不等于告警场次。","",
             "| 段 | 原始范围 | 原始帧 | 有效起报范围 | 首末起报时间 | 起报数 | 每头样本数 |",
             "|---|---|---:|---|---|---:|---:|"]
    for name,label in SPLIT.items():
        s = data["split"]
        i,j = s["raw_boundaries_half_open"][name]
        a,b = s["leakage_safe_start_ranges_half_open"][name]
        rows.append(f"| {label} | [{i},{j}) | {j-i} | [{a},{b}) | {time_at(a)} 至 {time_at(b-1)} "
                    f"| {b-a} | {(b-a)*4615:,} |")
    rows += ["","任务书的三段合计 2,866 帧，余下 14 帧不归入测试。候选起报按课程口径先保留 2,784 帧。"
             "有效起报另需 24 帧历史及完整 96 帧标签窗，三线使用相同集合。训练回放使用逐时历史空间偏置，"
             "验证与测试只使用训练期末偏置。训练、验证的校准后分数均为回顾性诊断。","",
             "| 产品 | 训练正例率 | 验证正例率 | 测试正例率 | 测试相对验证 |",
             "|---|---:|---:|---:|---:|"]
    for line,label in NAMES.items():
        a,b,c = [data["splits"][s][line]["summary"]["raw"]["prevalence"] for s in SPLIT]
        rows.append(f"| {label} | {a:.3%} | {b:.3%} | {c:.3%} | {c/b:.2f} 倍 |")
    rows += ["","任务书所举静稳验证期约 1.1% 最接近 3h×8。基率变化时，同一检测能力下精确率也会变化。"
             "阈值只来自验证集，分段结果不宜直接归因于模型优劣。","",
             "## 各线全方法比较","",
             "对每头分别在验证集拟合温度缩放、Platt、保序回归并保留原始概率。温度缩放和 Platt 采用正斜率，"
             "理论上保序，有限精度可能造成并列。保序回归可合并分数，AP 会变化。固定 0.01 步长在变换后能取到的"
             "告警集合也会变化。概率可信度改善不保证 FAR 下降。AP 使用所有不同分数处的精确率按召回增量加权，"
             "作为 PR 曲线面积的阶梯估计。BSS 以各头固定训练基率为参照，正值代表 Brier 改善。",
             "", "指标先逐头计算再等权平均。任一头分母为零，该头对应比率及其宏平均均记 NA，JSON 中为 null。"
             "FP、FN 为每头平均数。完整混淆矩阵、阈值和十箱统计见 [metrics.json](metrics.json)。"]
    for line,label in NAMES.items():
        spec = lock["products"][line]
        rows += ["",f"### {label}","",
                 f"版本 `{spec['version']}`，方案 `{spec['model']}`，第 {spec['epoch']} 轮，"
                 f"{spec['parameters']:,} 个模型参数。验证推荐方法为 {DESC[spec['method']]}。"
                 f"[逐头验证扫描](../experiments/issue10/frozen/{line}_validation.tsv)","",
                 "| 数据段 | 概率 | CSI | POD | FAR | 精确率 | HSS | AP | Brier | ECE | BSS | FP | FN |",
                 "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for part,s in SPLIT.items():
            for m in METHODS:
                r = data["splits"][part][line]["summary"][m]
                cells = [fmt(r[k],i<4) for i,k in enumerate(("CSI","POD","FAR","precision","HSS",
                                                             "ap","brier","ece","bss"))]
                rows.append("| "+" | ".join([s,DESC[m],*cells,f"{r['fp']:,.1f}",f"{r['fn']:,.1f}"])+" |")
    return rows


def appendix(data,lock):
    r = data["splits"]["test"]["1h_3h"]
    point = r["heads"][0]["methods"][r["method"]]["point"]
    t,f,a,b = [point[k] for k in ("tp","fp","fn","tn")]
    reverse = lock["products"]["1h_3h"]["heads"][0]["methods"]["raw"]["reverse"]
    return ["","## 可靠性图与校验","",
            "每条线合并头后画图，等宽十箱，左闭右开，末箱含 1。上排横轴为平均预测概率，纵轴为实际频率，"
            "空箱不画点。下排为对数样本量。表中的 ECE 先逐头计算，再等权汇总。"
            "[图中各箱数值](../figures/calibration/pooled_bins.tsv)与逐头 JSON 可核对。","",
            "![整段验证可靠性](../figures/calibration/validation.png)","",
            "![固定参数的测试可靠性](../figures/calibration/test.png)","",
            "### 混淆矩阵核对","",
            "手算示例使用 8 个格点，预测概率依次为 0.1 至 0.8，标签为 0、0、1、0、1、0、1、1。"
            "阈值 0.5，含等号，TP=3、FP=1、FN=1、TN=3。POD=3/4，FAR=1/4，精确率=3/4，CSI=3/5，"
            "HSS=2×(9−1)/(4×4+4×4)=0.5。单测 test_no_threshold_search_or_refit 用同一输入核对全部数值。"
            "无正例且无告警的反例由 test_undefined_and_bins 核对。","",
            f"测试抽查采用短临 0–1 h 的保序回归，阈值 {point['threshold']:.2f}。"
            f"TP={t}、FP={f}、FN={a}、TN={b}，总计 {t+f+a+b:,}。"
            f"CSI={t}/{t+f+a}={fmt(point['CSI'])}，POD={t}/{t+a}={fmt(point['POD'])}，"
            f"FAR={f}/{t+f}={fmt(point['FAR'])}，精确率={t}/{t+f}={fmt(point['precision'])}。"
            f"HSS=2×({t}×{b}−{f}×{a})/({t+a}×{a+b}+{t+f}×{f+b})={fmt(point['HSS'])}。","",
            f"验证帧 {reverse['origin']} 的短临首头原始概率，阈值从 {reverse['low']:.9g} 提至 "
            f"{reverse['high']:.9g}，告警格点从 {reverse['alerts'][0]} 降至 {reverse['alerts'][1]}。"
            "其余配置见[验证反向检查](../experiments/issue10/reverse.tsv)。不在测试集调整阈值。","",
            "## 版本与复现","",
            f"冻结标识 `{STUDY}`。训练种子 2026，固定基线为 PR #31 合并版本。"
            "3h×8 不启用四模型融合，新增降空报候选未满足双种子迁移要求。"
            "三线均沿用原始网格及标签。依据验证前段拟合、后段比较的逐头平均 Brier 及 ECE 确定推荐方法。"
            "整段验证重拟合各套校准器，每头各自扫描 0.01–0.99，步长 0.01，float32 概率 ≥ 阈值，"
            "最大 CSI 并列取低。所有测试方案只在其冻结点计一次混淆矩阵。","",
            "输入含 15/60/180/360 分钟次数、前一帧最大绝对电流、3×3 与 5×5 邻域、10 km 圆域、"
            "活跃格比例、上个完整小时的五要素和缺测标志、海陆代理、行列、距中心距离和日内正余弦。"
            "缺测值按训练预热期均值填补。4 快照的前 8 列先 log1p，再按训练均值和标准差标准化。"
            "3h×8 和短临模型置零列 9–18（从 0 起），短临在 sigmoid 前加训练期空间偏置。","",
            "[冻结清单](../experiments/issue10/frozen/manifest.json)含特征顺序、掩码、权重及偏置哈希、"
            "校准参数摘要和每头阈值。推理端按产品名、版本和头号读取本机 "
            "`model_training/local_outputs/issue10_final_v1/parameters.json`，"
            "使用 methods 下对应方法的 params 调用 issue10_calibration.apply。"
            "原始数据、权重、参数文件和逐帧预测均不上传。","",
            "使用 [模块环境与数据准备说明](../README.md)及 [#10 第一阶段产物](../experiments/issue10/README.md)。"
            "在仓库根目录运行，需原版输入、权重和校准文件。冻结和终评文件不允许覆盖为其他版本。"
            "终评回放使用 24 个 CPU 线程匹配原 sigmoid 舍入，先核对验证结果。"
            "只需核验汇总和重绘图件时，使用最后一条命令，不读取原始数据或权重。","",
            "~~~powershell",
            "$env:PYTHONPATH = 'model_training/local_outputs/issue8_cuda;model_training/local_outputs/issue6_deps;model_training/scripts'",
            "py -3.12 -m unittest discover -s model_training/tests",
            "py -3.12 model_training/scripts/issue10_freeze.py",
            "py -3.12 model_training/scripts/issue10_final.py --final",
            "py -3.12 model_training/scripts/issue10_publish.py",
            "~~~","","该结果是单月、单区域离线评测，无法定位单塔落雷，未验证实网部署效果。"]


def main():
    data,lock = base.read(SCORES),base.read(LOCK)
    check(data,lock)
    charts(data,FIG)
    text = "\n".join(build(data,lock)+appendix(data,lock))+"\n"
    REPORT.write_text(text,encoding="utf8",newline="\n")
    print("Verified 408 decisions, 4080 bins and 36 aggregates")


if __name__=="__main__":
    main()
