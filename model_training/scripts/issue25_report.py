"""Render #25 tables and charts from shareable validation aggregates only."""
import csv
import json
from statistics import mean
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D

LINES = {"1h_24": "1h×24", "3h_8": "3h×8", "1h_3h": "1h&3h"}
SEEDS = (2026, 2027)
COLORS = ("#1c537f", "#c35627", "#198576", "#8b5b9c")


def load(p):
    return json.loads(p.read_text(encoding="utf8"))


def fmt(x, digits=5):
    return "—" if x is None else f"{x:.{digits}f}"


def pct(x):
    return "—" if x is None else f"{x:.2%}"


def table(cols, rows):
    return ["| "+" | ".join(cols)+" |", "| "+" | ".join(["---"]*len(cols))+" |",
            *["| "+" | ".join(map(str,row))+" |" for row in rows], ""]


def graph(path, rows, selected, series):
    colors = COLORS
    groups = [("ref","bce","focal","tv"), ("ref","quarter","sample"),
              ("ref","hist8","no_met","no_space"), ("ref","context","combo"), ("e32",)]
    for mode in ("validation","train"):
        fig, axes = plt.subplots(5, 3, figsize=(13, 13), layout="constrained")
        for i, group in enumerate(groups):
            for j, (line, title) in enumerate(LINES.items()):
                ax = axes[i, j]
                if i == 0:
                    ax.set_title(title, weight="bold")
                for color, v in zip(colors, group):
                    for s, style in zip(SEEDS, ("-", "--")):
                        rec = rows[line,s,v]["record"]
                        y = [e[mode] for e in rec["curve"]]
                        ax.plot(range(1,len(y)+1),y,style,color=color,linewidth=1.7,
                                label=v if s==2026 else None)
                        if i==4:
                            ax.scatter(rec["chosen"],y[rec["chosen"]-1],s=35,c=color)
                if i==4:
                    for cap in (4,8,16,32):
                        ax.axvline(cap, lw=.8, color="#b7bfc6", zorder=0)
                    ax.set_xticks([1,4,8,16,24,32])
                    ax.set_xlabel("Epoch")
                else:
                    ax.set_xticks([1,2,3,4])
                if j==0:
                    ax.set_ylabel("Loss")
                    ax.legend(fontsize=8,ncol=2,frameon=False)
                ax.grid(axis="y",alpha=.22)
        fig.suptitle(f"{mode.title()} loss    /    2026 solid    2027 dashed    /    dots: selected budget epochs",fontsize=14)
        fig.savefig(path/f"{mode}.png",dpi=135)
        plt.close(fig)
    fig,axes=plt.subplots(4,3,figsize=(13,10),layout="constrained")
    for j,(line,title) in enumerate(LINES.items()):
        for i,k in enumerate(("CSI","POD","FAR","precision")):
            ax=axes[i,j]
            for v,c in zip(("ref",selected[line]["variant"]),colors):
                values=series[line,v,k]
                times=([1,3] if j==2 else [(idx+1)*(1 if j==0 else 3) for idx in range(len(values))])
                ax.plot(times,values,marker="o",markersize=3,label=v,color=c,linewidth=1.6)
            ax.set_xticks(([1,6,12,18,24],[3,6,9,12,15,18,21,24],[1,3])[j])
            ax.grid(axis="y",alpha=.22)
            if i==0:
                ax.set_title(title,weight="bold")
                ax.legend(frameon=False)
            if i==3:
                ax.set_xlabel("Window end (h)")
            if j==0:
                ax.set_ylabel(k)
    fig.suptitle("Validation by horizon   /   max CSI threshold per head   /   two-seed mean",fontsize=14)
    fig.savefig(path/"horizons.png",dpi=145)
    plt.close(fig)


def render(path):
    data=load(path/"models.json")
    rows={(r["product"],r["seed"],r["variant"]):r for r in data}
    selected=load(path/"selected_models.json")["products"]
    variants=list(dict.fromkeys(r["variant"] for r in data))
    def vals(p,v,key):
        return [rows[p,s,v]["summary"][key] for s in SEEDS]
    def avg(p,v,key):
        vs=vals(p,v,key)
        return mean(vs) if None not in vs else None
    with (path/"heads.tsv").open(encoding="utf8") as stream:
        best={(h["line"],int(h["seed"]),h["case"],int(h["head"])):h
              for h in csv.DictReader(stream,delimiter="\t") if h["mode"]=="best"}
    series={}
    for p in LINES:
        for v in ("ref",selected[p]["variant"]):
            for key in ("CSI","POD","FAR","precision"):
                series[p,v,key]=[mean(float(best[p,s,v,i][key]) for s in SEEDS)
                                 for i in range(1,len(selected[p]["windows"])+1)]
    graph(path,rows,selected,series)
    out=["# 高空报率专项实验 · 模型交接", "",
         "某地区电网 10 kV 线路脱敏样本（2026）。仅使用验证段选型。三条线独立比较，"
         "先对预测头等权平均，再对 2026、2027 等权平均。交接固定种子 2026，不能把双种子均值当成单份权重的成绩。", "",
         "## 哪些方案满足检出要求", "",
         "下表 CSI 各取逐头最优阈值。精确率、FAR 与 POD 来自另一组阈值，要求同头同种子达到原最大 CSI 点的 POD 下限。"
         "原模型也按这条规则重新选点。两套阈值均未校准。",""]
    overview=[]
    for p,title in LINES.items():
        v=selected[p]["variant"]
        a,b=avg(p,"ref","matched_precision"),avg(p,v,"matched_precision")
        overview.append([title,v,fmt(avg(p,"ref","best_CSI"),6),fmt(avg(p,v,"best_CSI"),6),
                         pct(a),pct(b),f"{100*(b-a):+.3f}",pct(avg(p,v,"matched_FAR")),pct(avg(p,v,"matched_POD"))])
    out+=table(["产品线","入选","原 CSI","新 CSI","原精确率","新精确率","变化百分点","新 FAR","新 POD"],overview)
    out+=["目标是让告警中真实落雷的占比提高。提高这个比例时，告警总量仍可能上升，须同时查看 FP 与 FN。"
          "验证段只有 334 个起报，时间窗口重叠。两个种子反映初始化波动，无法估计跨月泛化。"
          "高空报风险尚存，禁止直接用于实际告警。","",
          "## 怎样理解这次提升",""]
    changes=[]
    for p,title in LINES.items():
        v=selected[p]["variant"]
        def diff(k):
            return avg(p,v,k)-avg(p,"ref",k)
        changes.append([title, *[f"{diff('matched_'+k):+,.1f}" for k in ("alerts","fp","fn")],
                        f"{diff('brier'):+.6f}",f"{diff('ece'):+.6f}"])
    out += ["下表以 #9 为基准，前三列变化是达到检出下限后每头平均格点样本数的变化。"
            "后两列使用所有概率，没有阈值。",""]
    out+=table(["产品","Δ告警","Δ误报","Δ漏报","ΔBrier","ΔECE"],changes)
    if [selected[p]["variant"] for p in LINES] == ["combo","no_met","no_met"]:
        out += ["- **1h×24** 采用多尺度空间分支与四次方根权重的组合。"
                "更多真实落雷被捕获，告警总数也增加，空报率下降和误报格点增加同时出现。"
                "单独调整权重没有通过双种子要求，不能把组合收益全部归于权重。",
                "- **3h×8** 屏蔽气象组后误报、漏报都减少，但 Brier 与 ECE 都变差。"
                "交给 #10 时需要优先检查各概率箱预测值和实际频率的偏差。",
                "- **1h&3h** 屏蔽气象组后误报、漏报和两项概率误差均降低，"
                "但检出率仍低，精确率增幅不能代替漏报分析。",""]
    if all(avg(p,selected[p]["variant"],"bss")<0 for p in LINES):
        out += ["三条线入选模型的平均 Brier 技巧分数均为负，概率质量仍弱于固定训练基率。"
                "本次按满足检出下限后的精确率选型，不能据此认定原始概率已经可靠。",""]
    if all(avg(p,c,"matched_precision") is not None and
           avg(p,c,"matched_precision")<avg(p,"ref","matched_precision")
           for p in LINES for c in ("bce","focal","tv")):
        out+=["普通 BCE、Focal 和 Tversky+BCE 在三条线的匹配精确率都低于 #9。"
              "普通 BCE 的 Brier 更小，但在当前检出下限下需要承受更多误报。"
              "这些结论限于预案中的固定参数和当前验证段。",""]
    out+=["## 验证方法与可追溯记录","",
          "按 [训练前预案](plan.md) 执行。数据为 issue6_v2，2 km、65×71 全域。"
          "训练 [24,1911)，验证 [2006,2340)，每头 1,541,410 个格点样本。输入为 t 时刻已知的 25 列，"
          "先对前 8 列做 log1p，训练段拟合标准化，再做组消融。上一完整小时气象的缺测均值来自月初前六小时。"
          "no_met 同时去掉五要素与五个缺测标记，保留首小时覆盖代理。覆盖代理与部分缺测标记相关，"
          "单次组消融不能分别识别数值、缺测和真实海陆效应。no_space 去掉 box3、box5、disk10km。","",
          "四个快照从 t−45 分钟至 t，八个从 t−105 分钟至 t。每个快照含最长六小时统计，"
          "全历史最长分别覆盖 6 小时 45 分钟和 7 小时 45 分钟，起始不足时复制首个有效快照。"
          "八快照只把时空卷积的时间核从 4 改为 8。所有试验保留条件次数与峰值回归、MoE 均衡项。","",
          "训练轨迹在 4、8、16、32 轮上限复用前缀。低于历史最低验证总损失时保留权重，"
          "连续 4 轮未累计改善超过 0.0001 时停止。较高上限可能对应同一权重。"
          "秒数为训练循环至相应轮结束的累计时间，含逐轮验证，不含最终扫描。#9 计时另含目标准备，"
          "运行时有并发核验，耗时只用于粗略比较。","",
          "每头在 0.01 到 0.99 扫描 99 个阈值，等号告警。最大 CSI 并列取低阈值。固定检出下限后，"
          "先取 FAR 最小，再按 CSI 高、阈值低排序。无告警时精确率与 FAR 记 NA，"
          "达不到下限的头保留并使整条线匹配均值不可用。#9 原实现将零分母指标记 0。"
          "ECE 用十个等宽箱，BSS 为逐头 1−Brier/同头训练基率 Brier，再等权平均。负值表示弱于固定基率。","",
          "固定基率与持续性预测不重复拟合。持续性用同格点起报前 4 或 12 帧是否落雷，"
          "两个种子各按相应检出下限配对。简单对照不参加网络替换。","",
          "### 权重与采样","",
          "r 为训练段逐头负正样本比。原权重为 √r，quarter 和 combo 用 r 的四次方根。"
          "combo 对末快照的前 9 列做 7、17、33 格均值池化，经两层 1×1 卷积投影后加到分类 logits。"
          "Focal 的正类 α=0.75、γ=2。tv 由 70% 普通 BCE 与 30% Tversky 构成，FP/FN 系数为 0.7/0.3。"
          "详见 [配置](config.json) 与各运行记录的 pos_weight。","",
          "sample 保留 √r 权重和所有正例，训练分类项按头、格点独立保留 50% 负例，验证使用全量。"
          "随机数种子同训练种子，批量 16，每轮 118 次更新。下表为逐头权重范围和各轮累计实际采样比。",""]
    sampling=[]
    for p,title in LINES.items():
        def extent(case):
            w=rows[p,2026,case]["record"]["pos_weight"]
            return f"{min(w):.3f}–{max(w):.3f}"
        ratios=[]
        for s in SEEDS:
            curve=rows[p,s,"sample"]["record"]["curve"]
            ratios.append(fmt(sum(e["negatives"] for e in curve)/sum(e["positives"] for e in curve),3))
        sampling.append([title,extent("ref"),extent(selected[p]["variant"]),*ratios])
    out+=table(["产品","原权重","入选权重","负/正 2026","负/正 2027"],sampling)
    for p,title in LINES.items():
        w=selected[p]
        v=w["variant"]
        out += [f"## {title} · {v}", "",
                f"锁定第 {w['best_epoch']} 轮，版本 {w['version']}。下表检出匹配列以 % 计，"
                "差值为百分点。FP、FN 为匹配点平均每头的计数变化。组合 combo 单列，不能用于判断单项贡献。",""]
        t=[]
        for case in variants:
            a=avg(p,case,"matched_precision")
            fp=avg(p,case,"matched_fp")
            def change(key):
                return "—" if fp is None else f"{avg(p,case,key)-avg(p,'ref',key):+.1f}"
            t.append([case,fmt(avg(p,case,"best_CSI")),pct(avg(p,case,"matched_POD")),pct(a),
                      "—" if a is None else f"{100*(a-avg(p,'ref','matched_precision')):+.3f}",
                      change("matched_fp"),change("matched_fn"),fmt(avg(p,case,"brier")),fmt(avg(p,case,"ece")),
                      fmt(avg(p,case,"bss"),3),w["decisions"].get(case,"对照")])
        out+=table(["组","CSI","POD","精确率","Δ精确率","ΔFP","ΔFN","Brier","ECE","BSS","判断"],t)
        out+=["逐种子精确率在匹配点比较。末列列出实际训练轮次与选中轮次。",""]
        out+=table(["组","精确率 26 / 27","最大 CSI 26 / 27","参数","均秒","峰值 MiB","实际→最佳 26 / 27"],
                   [[c," / ".join(map(pct,vals(p,c,"matched_precision"))),
                     " / ".join(map(fmt,vals(p,c,"best_CSI"))),vals(p,c,"parameters")[0],
                     fmt(avg(p,c,"seconds"),2),fmt(max(vals(p,c,"peak_mib") or [0]),1) if c not in ("rate","persist") else "—",
                     " / ".join(f"{r}→{b}" for r,b in zip(vals(p,c,"epochs"),vals(p,c,"chosen"))) if c not in ("rate","persist") else "—"] for c in variants])
        for c in ("ref","rate"):
            diff=[avg(p,v,k)-avg(p,c,k) for k in ("brier","ece")]
            out.append(f"- 入选相对 {c} 的 Brier 变化 {diff[0]:+.6f}，ECE 变化 {diff[1]:+.6f}。")
        if any(avg(p,v,k)>avg(p,"ref",k) for k in ("brier","ece")):
            out.append("- 匹配精确率与概率误差存在取舍，交由 #10 重新校准。")
        out+=[""]
        csi=series[p,v,"CSI"]
        high=csi.index(max(csi))
        low=csi.index(min(csi))
        def interval(i):
            a,b=w["windows"][i]
            return f"{a//4}–{b//4} h"
        improved=sum(a>b for a,b in zip(csi,series[p,"ref","CSI"]))
        out+=[f"按双种子逐头最大 CSI，{len(csi)} 个窗口中有 {improved} 个优于原模型。"
              f"入选方案最高为 {interval(high)}（{csi[high]:.5f}），最低为 {interval(low)}（{csi[low]:.5f}）。",""]
        first=best[p,2026,v,1]
        a,b,c,d=[int(first[k]) for k in ("tp","fp","fn","tn")]
        out+=[f"**手算核对**　种子 2026 第 1 头，最大 CSI 阈值 {first['threshold']}，"
              f"TP、FP、FN、TN 为 {a}、{b}、{c}、{d}，合计 {a+b+c+d:,}。"
              f"CSI={a}/{a+b+c}={a/(a+b+c):.6f}，POD={a}/{a+c}={a/(a+c):.6f}，"
              f"FAR={b}/{a+b}={b/(a+b):.6f}，Precision={a}/{a+b}={a/(a+b):.6f}。"
              f"HSS=2(TP×TN−FP×FN)/[(TP+FN)(FN+TN)+(TP+FP)(FP+TN)]="
              f"{2*(a*d-b*c)}/{(a+c)*(c+d)+(a+b)*(b+d)}={float(first['HSS']):.6f}。",""]
        periods=rows[p,2026,v]["periods"]
        stats=[]
        for period in sorted(periods[0]):
            n,pos,fp,fn=[sum(h[period][k] for h in periods) for k in ("n","positives","fp","fn")]
            stats.append([period,n,pct(pos/n),fp,fn])
        out += [f"按种子 2026 入选权重的最大 CSI 点，起报小时按本地时间分段，全头合计。"
                f"空报最多为 {max(stats,key=lambda a:a[3])[0]} 时，漏报最多为 {max(stats,key=lambda a:a[4])[0]} 时。"
                "窗口重叠，样本为头×起报×格点，计数不代表独立雷暴场次。",""]
        out+=table(["起报小时","样本数","正率","FP","FN"],stats)
    out+=["## 同窗比较与时效","",
          "比较入选权重（种子 2026）的相同目标。仅比较首小时和前三小时，后续逐段头不与累计头混用。",""]
    same=[]
    for p,i in (("1h_24",1),("1h_3h",1),("3h_8",1),("1h_3h",2)):
        h=best[p,2026,selected[p]["variant"],i]
        same.append([LINES[p],i,f"0–{int(h['end'])//4} h",h["n"],pct(float(h["prevalence"])),
                     *[fmt(float(h[k])) for k in ("CSI","POD","FAR","precision")],h["fp"],h["fn"]])
    out+=table(["产品","头","窗口","样本","正率","CSI","POD","FAR","精确率","FP","FN"],same)
    for old,new in ((same[0],same[1]),(same[2],same[3])):
        out+=[f"- {new[2]} 同窗下，双头模型相对 {old[0]} 的 CSI 变化为 "
              f"{float(new[5])-float(old[5]):+.4f}，FP 变化 {int(new[-2])-int(old[-2]):+,}，"
              f"FN 变化 {int(new[-1])-int(old[-1]):+,}。"]
    out+=["","![最大 CSI 点的分提前量指标](horizons.png)","",
          "## 损失轨迹","",
          "每行依次为分类损失、权重与采样、历史与特征、空间与组合、轮数上限。"
          "实线 2026，虚线 2027。底行竖线为上限，圆点为最长预算选择的轮次。"
          "损失函数不同会改变损失尺度，禁止按跨组损失高低排序。","",
          "![训练损失](train.png)","","![验证损失](validation.png)","",
          "## 复验与交接","",
          "按 [模块说明](../../README.md) 复现。机器可读的 [候选索引](selected_models.json) 保存预处理、特征、"
          "权重及验证点。逐头 [指标与配对差](heads.tsv)、[扫描计数](scan.tsv)、[可靠性分箱](bins.tsv)、"
          "[逐轮记录](curves.tsv)、[双种子均值和范围](pairs.tsv) 与 [模型记录](models.json) 可独立核查。"
          "扫描表 cut_pct 为百分数，其余表中未格式化的比例为 0 到 1 小数，差值乘 100 得百分点。"
          "各 TSV 的 NA 指无定义、不可达或无该项成本。未在本任务中拟合校准器或评估测试集。"]
    (path/"report.md").write_text("\n".join(out)+"\n",encoding="utf8")


if __name__ == "__main__":
    render(Path(__file__).resolve().parents[1]/"results/issue25")
