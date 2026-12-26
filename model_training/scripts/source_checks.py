"""CSV-only v2 verification, independent Parquet reconciliation and weather ingest."""
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import duckdb
import numpy as np
import pyarrow.csv as csv
import pyarrow.compute as pc
import pyarrow.parquet as pq

from audit_source_data import TABLES, file_sha256
from build_lightning_products import FRAME_COUNT, GRID_ROWS, GRID_COLS

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
GRID = (GRID_ROWS, GRID_COLS)
CELLS = GRID_ROWS * GRID_COLS
WEATHER = ("precip", "temp", "rh", "press", "ws")
POINTS = "lightning_points_202606.csv"
OFFICIAL = ("SHA256SUMS.txt", "manifest.json", "load_data.py",
            "aggregate_lightning.py", "lightning_grid_15min.npz")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def verify_sources(data, manifest=ROOT / "csv_v2_sha256.json"):
    expected = json.loads(manifest.read_text(encoding="utf-8"))
    check(set(expected) == set(TABLES), "自建清单与八张源表不符")
    hashes = {}
    for name, digest in expected.items():
        source = data / name
        check(source.is_file(), f"缺少文件 {name}")
        hashes[name] = file_sha256(source)
        if hashes[name] != digest:
            # Git for Windows may check out LF blobs as CRLF.
            normalized = hashlib.sha256()
            with source.open("rb") as stream:
                for line in stream:
                    normalized.update(line.replace(b"\r\n", b"\n"))
            check(normalized.hexdigest() == digest, f"{name} 校验失败，文件内容已变化")
    return hashes


def run_script(name, *args):
    proc = subprocess.run([sys.executable, "-X", "utf8", str(HERE / name), *args],
                          capture_output=True, encoding="utf-8", errors="replace")
    check(proc.returncode == 0, f"{name} 校验失败，请检查本地审计结果。{proc.stderr[-400:]}")


def audit(data, out):
    official = {name: [str(p.relative_to(data)) for p in data.rglob(name)] for name in OFFICIAL}
    hashes = verify_sources(data)
    path = out / "source_audit.json"
    run_script("audit_source_data.py", "--data-dir", data, "--output", path)
    report = json.loads(path.read_text(encoding="utf-8"))
    check(report["ok"], "源表审计失败")
    for name, info in report["tables"].items():
        check(info["sha256"] == hashes[name], f"审计期间源文件变化 {name}")
        for col in info["primary_key_columns"]:
            check(info["fields"][col]["missing"] == 0, f"{name} 主键 {col} 为空")
    for fk in report["foreign_keys"]:
        table = report["tables"][Path(fk["local_file"]).name]
        expected = report["lightning_in_grid_rows"] if fk["where"] else table["rows"]
        check(fk["checked_non_empty_values"] == expected, "外键缺失 " + fk["local_column"])
    # The supplied v2 identifiers and placeholder names are pinned by the manifest.
    lines = csv.read_csv(data / "lines.csv").to_pydict()
    check(all(x.startswith("示范馈线") for x in lines["line_name"])
          and all(x.startswith("某") for x in lines["unit"] + lines["district"]),
          "线路脱敏占位检查失败")
    return report, official


def partition(data, out):
    table = csv.read_csv(data / POINTS)
    days = pc.strftime(table["time"], format="%Y-%m-%d")
    expected = {f"2026-06-{d:02d}" for d in range(1, 31)}
    check(set(days.unique().to_pylist()) == expected, "落雷日期分区不完整或越界")
    root = out / "lightning"
    for day in sorted(expected):
        part = root / f"date={day}"
        part.mkdir(parents=True, exist_ok=True)
        pq.write_table(table.filter(pc.equal(days, day)), part / "points.parquet",
                       compression="zstd")
    return root


def compare_grid(actual, reference):
    check(actual.shape == reference.shape, "格点场形状不一致")
    diff = actual != reference
    if diff.any():
        t, row, col = np.unravel_index(diff.argmax(), diff.shape)
        raise ValueError(f"逐格对账失败，共 {diff.sum()} 处，首处 6 月 {t//96+1} 日"
                         f" 帧 {t} 行 {row} 列 {col}")


def reconcile(db, root, reference, rows):
    db.read_parquet(str(root / "date=*" / "*.parquet"), hive_partitioning=True).create_view("points")
    size, days, bad = db.execute("""
        SELECT count(*), count(distinct date),
               count(*) FILTER (WHERE date IS DISTINCT FROM CAST(time AS DATE)
                    OR in_grid IS NULL OR in_grid NOT IN (0,1) OR current_ka IS NULL
                    OR NOT isfinite(current_ka))
        FROM points
    """).fetchone()
    check((size, days, bad) == (rows, 30, 0), "Parquet 行数、日期分区或落雷字段异常")
    groups = db.execute("""
        SELECT floor(epoch(time - TIMESTAMP '2026-06-01') / 900)::INTEGER AS frame,
               cell_id, count(*) AS n
        FROM points WHERE in_grid = 1 GROUP BY 1, 2
    """).fetchnumpy()
    t, cell = groups["frame"], groups["cell_id"]
    check(t.min() >= 0 and t.max() < FRAME_COUNT and cell.min() >= 0 and cell.max() < CELLS,
          "落雷帧或格点越界")
    actual = np.zeros((FRAME_COUNT, CELLS), dtype=np.uint32)
    actual[t, cell] = groups["n"]
    compare_grid(actual.reshape(FRAME_COUNT, *GRID), reference)
    check(actual.sum() == 372914, "入格落雷次数偏离任务书")
    return dict(partitions=days, total=size, in_grid=int(actual.sum()),
                compared=actual.size, differences=0)


def weather_cube(db, path):
    db.read_csv(str(path), header=True).create_view("weather")
    values = db.execute("""
        SELECT epoch(time - TIMESTAMP '2026-06-01') AS seconds,
               cell_id, precip, temp, rh, press, ws FROM weather
    """).fetchnumpy()
    sec = values["seconds"]
    check((sec % 3600 == 0).all() and sec.min() == 0 and sec.max() == 719 * 3600
          and np.unique(sec).size == 720, "气象时间范围或整点检查失败")
    hours = (sec // 3600).astype(int)
    cube = np.full((720, CELLS, len(WEATHER)), np.nan, np.float32)
    for i, name in enumerate(WEATHER):
        cube[hours, values["cell_id"], i] = np.ma.filled(values[name], np.nan)
    check(not np.isinf(cube).any(), "气象要素存在无穷值")
    return cube.reshape(720, *GRID, len(WEATHER))
