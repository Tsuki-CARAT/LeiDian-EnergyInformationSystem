"""Issue 6: verify the local CSV edition and build aligned model inputs."""
import argparse
import json
from datetime import timedelta
from importlib.metadata import version, PackageNotFoundError
import platform
import sys
from pathlib import Path

import duckdb
import numpy as np

from source_checks import (ROOT, POINTS, CELLS, audit, check, dump, file_sha256,
                           partition, reconcile, run_script, weather_cube)
from training_features import generate, training_ranges
from feature_quality import audit_features
from build_lightning_products import START, LABEL_START_COUNT, pack_cells
from taskbook_split import BOUNDARIES, MAX_HORIZON_FRAMES

PRODUCTS = {
    "1h×24": ("labels_1h_24_packed", [(i, i+4) for i in range(0, 96, 4)]),
    "3h×8": ("labels_3h_8_packed", [(i, i+12) for i in range(0, 96, 12)]),
    "1h&3h": ("labels_1h_3h_packed", [(0, 4), (0, 12)]),
}


def stamp(t):
    return (START + timedelta(minutes=t*15)).strftime("%m-%d %H:%M")


def verify_labels(archive, counts):
    # Independent prefix sums verify every bit, including the last candidate.
    prefix = np.zeros((len(counts)+1, *counts.shape[1:]), np.uint32)
    np.cumsum(counts, axis=0, out=prefix[1:])
    n = LABEL_START_COUNT
    stats = {}
    for product, (key, windows) in PRODUCTS.items():
        packed = archive[key]
        check(packed.shape == (len(windows), n, (CELLS+7)//8), f"{product} 标签形状错误")
        rates = {name: [] for name in training_ranges()}
        for i, (a, b) in enumerate(windows):
            flag = prefix[b:b+n] > prefix[a:a+n]
            check(np.array_equal(pack_cells(flag), packed[i]), f"{product} 第 {i+1} 头标签不一致")
            for name, (lo, hi) in training_ranges().items():
                check(hi-1+MAX_HORIZON_FRAMES <= BOUNDARIES[name][1], "标签跨段")
                rates[name].append(float(flag[lo:hi].mean()))
        stats[product] = rates
    return stats


def environment():
    versions = {"python": platform.python_version()}
    for name in ("numpy", "pandas", "scipy", "scikit-learn", "matplotlib", "duckdb", "polars", "pyarrow"):
        try:
            versions[name] = version(name)
        except PackageNotFoundError:
            versions[name] = "未安装"
    return versions


def report_text(audit_log, quality, config):
    grid = quality["grid"]
    lines = [
        "# 某地区电网 10 kV 线路脱敏样本（2026） · 训练输入校验",
        "",
        "在仓库根目录按 model_training/README.md 准备依赖后执行 "
        "`python model_training/scripts/01_data_check.py`。运行单测用 "
        "`python -m unittest discover -s model_training/tests -v`。",
        "",
        "## 数据与对账",
        "",
        "学生清洁版 v2，2026 年 6 月虚拟本地时间。自建清单来自 19c0556 的 Git LF 内容，"
        "原始字节哈希和逐字段缺测数见本地 source_audit.json。主键、外键、网格编号及线路脱敏占位检查通过。"
        "落雷明细没有指定主键，保留同刻多次回击。历史故障只核对台账，排除在训练输入之外。",
        "",
        "| 文件 | 行数 | 最早记录 | 最晚记录 |",
        "|---|---:|---|---|",
    ]
    for name, table in audit_log["tables"].items():
        lines.append(f"| {name} | {table['rows']:,} | {table['time_min'] or '—'} | {table['time_max'] or '—'} |")
    lines += [
        "",
        f"保留全部落雷明细，按日写入 {grid['partitions']} 个 Parquet 分区。"
        f"DuckDB 按事件时间向下取整，与 CSV 重建 NPZ 比较 {grid['compared']:,} 个帧格，"
        f"差异 {grid['differences']}。入格 {grid['in_grid']:,} 次，占 {grid['in_grid']/grid['total']:.4%}。"
        "全月 2,880 帧，每 15 分钟一帧，首帧 06-01 00:00，末帧 06-30 23:45。"
        "网格西南为原点，行向北、列向东，cell_id = row × 71 + col。",
        "",
        "官方比对待验，尚无课程方确认。当前 CSV 版缺少 " +
        "、".join(k for k, v in quality["official_files"].items() if not v) +
        "。本地重建与双路径对账仅覆盖本版。取得原包后须核对官方清单、运行原脚本、逐格比对官方场并复核切分索引。",
        "",
        "## 时间与标签",
        "",
        "缺少官方索引，暂按任务书数量从月初连续划分。2,006 + 429 + 431 = 2,866，"
        "末 14 帧不分配。按课程统一使用 [0,2784) 候选，末 96 帧不作起报。"
        "理论上 t=2784 恰能覆盖 [2784,2880)，按课程约定舍弃。"
        "三线共享 96 帧隔离，验证与测试可读取此前已知历史。"
        "原始段剔除数包含月末非候选，原因按历史不足、非候选、跨段依次互斥计数。",
        "",
        "| 段 | 原始首末时间 | 原始 | 候选 | 历史不足 | 非候选 | 跨段 | 有效 | 有效起报首末 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for name, (lo, hi) in training_ranges().items():
        a, b = BOUNDARIES[name]
        c = min(b, LABEL_START_COUNT)
        lines.append(f"| {name} | {stamp(a)} 至 {stamp(b-1)} | {b-a} | {c-a} | {lo-a} | "
                     f"{b-c} | {c-hi} | {hi-lo} | {stamp(lo)} 至 {stamp(hi-1)} |")
    lines += [
        "",
        "各头以起报帧为首帧，半开区间内有落雷即为正类。全部候选逐头通过前缀和独立复核。"
        "下表为有效起报的全格点正样本率，各头等权。逐头明细见本地 data_quality.json。",
        "",
        "| 产品线 | 训练 | 验证 | 测试 |",
        "|---|---:|---:|---:|",
    ]
    for product, splits in quality["positive_rates"].items():
        lines.append(f"| {product} | " + " | ".join(f"{np.mean(v):.5%}" for v in splits.values()) + " |")
    lines += [
        "",
        "任务书静稳期约 1.1% 需区分标签窗口和统计域。稀有事件使验证阈值对少数雷暴敏感，"
        "应逐线在验证集选阈值并冻结，测试集只作终评。",
        "",
        "## 训练输入",
        "",
        f"float32 形状 {tuple(config['shape'])}，全量有限。首 24 帧仅占位。"
        f"气象缺测 {quality['weather_missing']:.4%}，分母含未写行的格点小时和五要素。"
        "使用上一完整小时，缺测取训练起始六小时同要素观测均值并附缺测标志。"
        "首小时观测覆盖仅代理海陆及域外范围，无法区分海洋与观测盲区。"
        "三段首末有效起报截断未来输入后结果一致。随机切分会使相邻样本共享标签窗口，"
        "使用起报后观测会暴露预测目标，两者都会造成评估虚高。2 km 结果不可用于单塔定位。",
        "",
        "标签窗完整的训练起报有 "
        f"{config['split_reference']['label_only_counts']['train']:,} 帧，"
        f"扣除预热后有效训练起报 {config['split_reference']['leakage_safe_start_counts']['train']:,} 帧。"
        "NPZ、特征配置与掩码均按有效范围计算逐头正样本率。",
        "",
        f"首小时覆盖 {quality['proxy_coverage']['cells']:,} 格，"
        f"全月有 {quality['proxy_coverage']['changed_cells']} 格出现覆盖变化。"
        "逐列分布、气象填补对比、训练相关性与覆盖图见本地 feature_quality.md。",
        "",
        "运行版本为 " + "、".join(f"{k} {v}" for k, v in quality["versions"].items()) + "。",
    ]
    return "\n".join(lines) + "\n"


def build(data, out):
    check(data.is_dir(), "数据目录缺失")
    check(sys.version_info >= (3, 10), "请使用 Python 3.10+")
    audit_log, official = audit(data, out)
    print("八表校验通过，重建落雷场与标签", flush=True)
    path = out / "lightning_grid_15min.npz"
    run_script("build_lightning_products.py", "--lightning-csv", data / POINTS, "--output-npz", path)
    with np.load(path, allow_pickle=False) as archive, duckdb.connect() as db:
        counts = archive["lightning_count"]
        grid = reconcile(db, partition(data, out), counts, audit_log["tables"][POINTS]["rows"])
        expected_times = [(START + timedelta(minutes=15*i)).isoformat() + "+08:00"
                          for i in range(len(counts))]
        check(np.array_equal(archive["frame_times"], expected_times), "NPZ 时间索引未对齐")
        rates = verify_labels(archive, counts)
        metadata = json.loads(str(archive["metadata_json"]))
        for product, key in zip(PRODUCTS, ("1h_24", "3h_8", "1h_3h")):
            for i, head in enumerate(metadata["positive_cell_rate_by_head"][key]):
                for name, values in rates[product].items():
                    check(head["leakage_safe_split_positive_cell_rate"][name] == values[i],
                          f"{product} 第 {i+1} 头 {name} 有效正样本率不一致")
        weather = weather_cube(db, data / "weather_1h_2km.csv")
        print("对账、标签通过，生成训练输入", flush=True)
        config = generate(out, counts, archive["max_abs_current_ka"], weather)
    check(config["split_reference"] == metadata["split_reference"], "标签与特征时间段不一致")
    print("复核有效起报、气象覆盖与特征质量", flush=True)
    coverage = audit_features(out, weather, config)
    quality = dict(versions=environment(), pipeline="issue6-v2", random_seed=None,
                   proxy_coverage=coverage, split_reference=config["split_reference"],
                   code_sha256={p.name: file_sha256(p) for p in sorted((ROOT / "scripts").glob("*.py"))
                                if p.name in {"01_data_check.py", "source_checks.py", "training_features.py", "feature_quality.py",
                                              "build_lightning_products.py", "audit_source_data.py", "validate_csv.py"}},
                   split_sha256=file_sha256(ROOT / "taskbook_split.py"), official_files=official, official_status="待验",
                   grid=grid, positive_rates=rates, weather_missing=float(np.isnan(weather).mean()),
                   source_manifest=file_sha256(ROOT / "csv_v2_sha256.json"),
                   sha256={p.name: file_sha256(p) for p in sorted(out.iterdir()) if p.is_file()})
    (out / "data_check.md").write_text(report_text(audit_log, quality, config), encoding="utf-8")
    dump(out / "data_quality.json", quality)
    print("本地校验完成，官方对照待验", out, grid, config["shape"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT.parent / "02_原始数据")
    parser.add_argument("--run", default="issue6_v2", help="local_outputs 下的新目录名")
    args = parser.parse_args()
    try:
        check(args.run.isidentifier(), "运行名只能用标识符")
        out = ROOT / "local_outputs" / args.run
        check(not out.exists(), "运行目录已存在，请用 --run 指定新名称，避免混用旧数据")
        out.mkdir(parents=True)
        build(args.data_dir.resolve(), out)
    except Exception as error:
        print(f"数据校验失败，停止下游。{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
