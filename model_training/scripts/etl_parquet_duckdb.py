"""Task-book §§2.3, 3. Run from the repository root with the project Python."""

import argparse
import hashlib
import os
import platform
import sys
import tempfile
from importlib.metadata import version

if __name__ == "__main__":
    # Polars reads this only when the pool is first initialized.
    for key in (
        "POLARS_MAX_THREADS",
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[key] = "4"

import duckdb
import numpy as np
import pyarrow as pa
from m2_eda import FIGURES, analyze
from m2_store import (
    DAYS,
    DB,
    GZIP,
    INPUT,
    LOCAL,
    PATTERN,
    TABLES,
    integrity,
    plan_check,
    prepare,
    read,
    refresh,
    verify_splits,
)
from m2_workloads import benchmark, compare, microbatch, sql_grid, stress
from source_checks import ROOT, WEATHER, check, dump, file_sha256, run_script
from training_features import frame, position, weather_fit

RESULTS = ROOT / "results"
RULES = {
    "G1": ("八个 CSV 与自建 v2 清单及 #6 一致，官方清单另列", "停止下游，恢复原文件并核对清单"),
    "G2": (
        "378741 条落雷、372914 入格、入格率约 98.46%、六月 30 分区、720 气象小时",
        "停止下游，定位范围或外键差异",
    ),
    "G3": (
        "2880 × 4615 个帧格的次数和绝对电流峰值与本地 NPZ 完全一致",
        "停止下游，定位日期、格点和字段",
    ),
    "G4": ("时间顺序 2006/429/431，预热 24 帧，96 帧标签不跨段", "停止下游，修正时间掩码后重算"),
    "G5": (
        "四路径及两档压测各三轮、微批对账、EDA 与报告均可复核",
        "补齐依赖、脚本和结果后重新执行",
    ),
}


def machine():
    cpu = platform.processor() or platform.machine()
    if sys.platform == "win32":
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        ) as key:
            cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
    return dict(
        cpu=cpu,
        logical_cores=os.cpu_count(),
        os=platform.platform(),
        python=platform.python_version(),
        versions={
            k: version(k)
            for k in ("numpy", "pandas", "duckdb", "polars", "pyarrow", "matplotlib", "scipy")
        },
    )


def gate(report, key, fn):
    record = report["gates"][key]
    try:
        record["actual"] = fn()
        record["status"] = "通过"
    except Exception as exc:
        record.update(status="失败", actual=str(exc))
        dump(LOCAL / "last_failure.json", report)
        raise ValueError(f"{key} 失败，{record['on_failure']}。{exc}") from exc
    return record["actual"]


def reconcile(db, archive):
    expected = (
        archive["lightning_count"].reshape(2880, 4615),
        archive["max_abs_current_ka"].reshape(2880, 4615),
    )
    got = sql_grid(db)
    compare(got, expected)
    check(got[0].sum() == 372914, "总次数异常")
    return dict(
        total=int(got[0].sum()),
        compared=got[0].size,
        count_differences=0,
        peak_differences=0,
        plan=plan_check(db),
    )


def splits():
    with np.load(INPUT / "origins.npz") as masks:
        info = verify_splits(masks, read(INPUT / "feature_config.json")["split_reference"])
        i = np.arange(2784)
        valid = masks["train"] | masks["validation"] | masks["test"]
        check(
            np.array_equal(masks["frame"], i)
            and np.array_equal(masks["valid"], valid)
            and np.array_equal(masks["last_lightning"], np.where(valid, i - 1, -1))
            and np.array_equal(masks["weather_hour"], np.where(valid, i // 4 - 1, -1)),
            "历史特征索引错位",
        )
    return info


def feature_replay(db, ref):
    query = "SELECT date_diff('hour', TIMESTAMP '2026-06-01', time) AS hr, cell_id, "
    rows = db.execute(query + ", ".join(WEATHER) + " FROM weather_1h_2km").fetchnumpy()
    cube = np.full((720, 4615, 5), np.nan, np.float32)
    for i, field in enumerate(WEATHER):
        cube[rows["hr"], rows["cell_id"], i] = np.ma.filled(rows[field], np.nan)
    cube = cube.reshape(720, 65, 71, 5)
    config = read(INPUT / "feature_config.json")
    tensor = np.load(INPUT / "features.npy", mmap_mode="r")
    count, peak = (x.reshape(-1, 65, 71) for x in ref)
    check(tensor.shape == (2784, 65, 71, 25), "训练特征维度异常")
    for t in config["prefix_replay"]:
        past = cube[: t // 4]
        actual = frame(t, count[:t], peak[:t], past, weather_fit(past), position())
        check(np.array_equal(actual, tensor[t]), f"Parquet 复算特征错位 {t}")
    check(len(config["prefix_replay"]) == 6, "必须覆盖三段首末起报")
    return dict(origins=config["prefix_replay"], columns=config["columns"], differences=0)


def text_hashes(paths):
    return {
        p.relative_to(ROOT).as_posix(): hashlib.sha256(
            p.read_text(encoding="utf8").encode("utf8")
        ).hexdigest()
        for p in paths
    }


def evidence(report, db, archive):
    from m2_reports import write_reports

    ref = sql_grid(db)
    report.update(
        machine=machine(),
        threads=4,
        repetitions=3,
        features=feature_replay(db, ref),
        microbatch=microbatch(db, ref),
    )
    print("四路径对账和放大压测", flush=True)
    report["baseline"] = benchmark(db, TABLES / "lightning", GZIP, ref)
    report["stress"] = {}
    for factor in (10, 50):
        with tempfile.TemporaryDirectory(dir=LOCAL) as scratch:
            result = stress(PATTERN, scratch, ref, factor)
            report["stress"][str(factor)] = result
            print(f"{factor}× 已核对 {result['rows']:,} 行", flush=True)
    report["eda"] = analyze(db, archive, ref)
    check(
        np.isclose(
            report["eda"]["weather"]["overall"],
            read(INPUT / "data_quality.json")["weather_missing"],
        ),
        "气象缺测口径不同",
    )
    report["scripts_sha256_lf"] = text_hashes(
        [
            ROOT / "scripts" / name
            for name in (
                "etl_parquet_duckdb.py",
                "m2_store.py",
                "m2_workloads.py",
                "m2_eda.py",
                "m2_reports.py",
                "source_checks.py",
                "training_features.py",
                "01_data_check.py",
                "04_line_risk.py",
            )
        ]
        + [ROOT / "taskbook_split.py", ROOT / "notebooks/01_eda.ipynb"]
    )
    report["freeze_id"] = read(ROOT / "experiments/issue10/frozen/manifest.json")["freeze_id"]
    report["parquet_sha256"] = {
        p.relative_to(TABLES).as_posix(): file_sha256(p) for p in sorted(TABLES.rglob("*.parquet"))
    }
    write_reports(report, RESULTS)
    paths = [RESULTS / name for name in ("data_audit.md", "lineage.md", "bigdata_perf.md")]
    figures = {
        name: file_sha256(FIGURES / name)
        for name in ("timeline.png", "labels.png", "spatial.png", "weather.png")
    }
    return dict(
        reports_sha256_lf=text_hashes(paths),
        figures_sha256=figures,
        verified_runs=12,
        stress_runs=6,
        command="python model_training/scripts/etl_parquet_duckdb.py",
    )


def prerequisites():
    if not INPUT.exists():
        run_script("01_data_check.py")
    return integrity()


def run(day=None):
    pa.set_cpu_count(4)
    pa.set_io_thread_count(4)
    LOCAL.mkdir(parents=True, exist_ok=True)
    report = dict(
        edition="CSV v2",
        gates={
            k: dict(expected=x, on_failure=y, actual=None, status="未执行")
            for k, (x, y) in RULES.items()
        },
    )
    gate(report, "G1", prerequisites)
    if day:
        print(refresh(day))
        return
    with duckdb.connect(str(DB), config={"threads": 4}) as db:
        gate(report, "G2", lambda: prepare(db))
        with np.load(INPUT / "lightning_grid_15min.npz") as archive:
            gate(report, "G3", lambda: reconcile(db, archive))
            gate(report, "G4", splits)
            gate(report, "G5", lambda: evidence(report, db, archive))
    tmp = LOCAL / "quality.partial"
    dump(tmp, report)
    check(read(tmp) == report, "质量报告无法无损回读")
    os.replace(tmp, RESULTS / "data_quality.json")
    print("CSV v2 的 G1–G5 通过，官方对照待验。")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--day", choices=DAYS, help="仅回放已建仓的指定日，不修改训练目录或其他分区")
    run(cli.parse_args().day)
