"""Verify Issue 6 assets, mirror daily Parquet and build a local DuckDB catalog."""

import gzip
import hashlib
import json
import os
import shutil
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pyarrow.compute as pc
import pyarrow.csv as csv
import pyarrow.parquet as pq
from audit_source_data import EXPECTED_ROWS
from source_checks import OFFICIAL, POINTS, ROOT, check, file_sha256, verify_sources

sys.path.insert(0, str(ROOT))
from taskbook_split import split_summary, training_ranges  # noqa: E402

DATA = ROOT.parent / "02_原始数据"
INPUT = ROOT / "local_outputs/issue6_v2"
LOCAL = ROOT / "local_outputs/issue7"
TABLES = LOCAL / "parquet"
DAYS = [date(2026, 6, d).isoformat() for d in range(1, 31)]
DB = LOCAL / "lightning.duckdb"
GZIP = LOCAL / (POINTS + ".gz")
PATTERN = TABLES / "lightning/date=*/*.parquet"
PLAN_SQL = """
SELECT cell_id, count(*) AS strokes, max(abs(current_ka)) AS peak
FROM points WHERE date = DATE '2026-06-15' AND in_grid=1 AND current_ka < -10
GROUP BY cell_id
"""


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def integrity():
    hashes = verify_sources(DATA)
    q = read(INPUT / "data_quality.json")
    check(q["pipeline"] == "issue6-v2" and q["grid"]["differences"] == 0, "缺少 #6 对账记录")
    check(
        q["sha256"]["source_audit.json"] == file_sha256(INPUT / "source_audit.json"),
        "#6 源表校验记录已变化",
    )
    audit = read(INPUT / "source_audit.json")
    check(
        audit["ok"] and all(audit["tables"][k]["sha256"] == v for k, v in hashes.items()),
        "输入与 #6 实际版本不同",
    )
    for name in ("lightning_grid_15min.npz", "origins.npz", "feature_config.json", "features.npy"):
        check(q["sha256"][name] == file_sha256(INPUT / name), f"#6 归档变化 {name}")
    return dict(
        raw=hashes,
        csv_manifest=read(ROOT / "csv_v2_sha256.json"),
        manifest_policy="按自建八表清单先比较原字节，再仅允许 CRLF 归一化为 LF",
        local_status="通过",
        official_present={n: any(DATA.rglob(n)) for n in OFFICIAL},
        official_status="待验",
        issue6={
            name: q["sha256"][name]
            for name in (
                "lightning_grid_15min.npz",
                "origins.npz",
                "feature_config.json",
                "features.npy",
            )
        },
    )


def partition_path(folder, day):
    check(day in DAYS, "日期必须在 2026 年 6 月")
    return folder / "lightning" / ("date=" + day) / "points.parquet"


def rebuild_day(table, day, folder):
    path = partition_path(folder, day)
    part = table.filter(pc.equal(pc.strftime(table["time"], format="%Y-%m-%d"), day))
    check(len(part) > 0, "重跑分区为空")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".partial")
    pq.write_table(part, tmp, compression="zstd")
    check(pq.ParquetFile(tmp).read().equals(part), "按日写入回读失败")
    os.replace(tmp, path)
    return len(part)


def gzip_input():
    with (DATA / POINTS).open("rb") as source, GZIP.open("wb") as out:
        with gzip.GzipFile(filename="", fileobj=out, mode="wb", compresslevel=6, mtime=0) as gz:
            shutil.copyfileobj(source, gz)
    with gzip.open(GZIP, "rb") as f:
        check(hashlib.sha256(f.read()).hexdigest() == file_sha256(DATA / POINTS), "gzip 往返不一致")
    return csv.read_csv(GZIP)


def refresh(day):
    table = csv.read_csv(DATA / POINTS)
    before = {d: file_sha256(partition_path(TABLES, d)) for d in DAYS if d != day}
    size = rebuild_day(table, day, TABLES)
    check(
        all(file_sha256(partition_path(TABLES, d)) == h for d, h in before.items()),
        "重跑影响其他日期",
    )
    check(
        pq.ParquetFile(partition_path(TABLES, day))
        .read()
        .equals(pq.ParquetFile(partition_path(INPUT, day)).read()),
        "重跑与 #6 不符",
    )
    return dict(day=day, rows=size, unchanged=len(before), equal=True)


def prepare(db):
    TABLES.mkdir(parents=True, exist_ok=True)
    table = gzip_input()
    days = pc.strftime(table["time"], format="%Y-%m-%d")
    check(set(days.unique().to_pylist()) == set(DAYS), "日期不完整")
    for d in DAYS:
        src, dest = partition_path(INPUT, d), partition_path(TABLES, d)
        check(
            pq.ParquetFile(src).read().equals(table.filter(pc.equal(days, d))), f"#6 分区不一致 {d}"
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    check(len(list((TABLES / "lightning").glob("date=*/*.parquet"))) == 30, "日分区文件数异常")
    replay = refresh("2026-06-15")
    rows = {}
    for name, expected in EXPECTED_ROWS.items():
        view = "points" if name == POINTS else Path(name).stem
        path = PATTERN if name == POINTS else TABLES / (view + ".parquet")
        if name != POINTS:
            raw = csv.read_csv(DATA / name)
            pq.write_table(raw, path, compression="zstd")
            # Parquet promotes Arrow timestamp[s] to [ms]. A safe cast rejects any loss.
            restored = pq.read_table(path).cast(raw.schema, safe=True)
            check(raw.equals(restored), "业务表转存后列值变化 " + name)
        location = path.as_posix().replace("'", "''")
        db.execute(f"""CREATE OR REPLACE VIEW "{view}" AS
                   SELECT * FROM read_parquet('{location}', hive_partitioning=true)""")
        rows[name] = db.execute(f'SELECT count(*) FROM "{view}"').fetchone()[0]
        check(rows[name] == expected, f"{name} 预期 {expected} 行，实测 {rows[name]}")
    db.execute("""CREATE OR REPLACE VIEW line_events AS
        SELECT p.*, c.line_id FROM points p JOIN
        (SELECT DISTINCT line_id, cell_id FROM towers WHERE in_grid=1) c USING(cell_id)
        WHERE p.in_grid=1""")
    n, first, last, errors = db.execute("""
        SELECT count(*) FILTER (WHERE in_grid=1), min(time), max(time),
               count(*) FILTER (WHERE date IS DISTINCT FROM time::DATE OR time IS NULL
               OR in_grid IS NULL OR in_grid NOT IN (0,1) OR NOT isfinite(current_ka)
               OR current_ka IS NULL OR (in_grid=1 AND ("row" NOT BETWEEN 0 AND 64 OR
               col NOT BETWEEN 0 AND 70 OR cell_id IS DISTINCT FROM "row"*71+col)))
        FROM points""").fetchone()
    check(
        n == 372914
        and not errors
        and first.date().isoformat() == DAYS[0]
        and last.date().isoformat() == DAYS[-1],
        "落雷时间、格点映射或入格数异常",
    )
    hours, cells, earliest, latest = db.execute("""
        SELECT count(distinct time), count(distinct cell_id), min(time), max(time)
        FROM weather_1h_2km""").fetchone()
    check(
        hours == 720
        and cells == 1968
        and str(earliest) == "2026-06-01 00:00:00"
        and str(latest) == "2026-06-30 23:00:00",
        "气象时空范围异常",
    )
    return dict(
        rows=rows,
        in_grid=n,
        rate=n / rows[POINTS],
        first=first.isoformat(),
        last=last.isoformat(),
        weather_hours=hours,
        weather_cells=cells,
        replay=replay,
        gzip_bytes=GZIP.stat().st_size,
        gzip_sha256=file_sha256(GZIP),
        parquet_bytes=sum(partition_path(TABLES, d).stat().st_size for d in DAYS),
    )


def plan_check(db):
    def visit(nodes):
        for node in nodes:
            yield node
            yield from visit(node["children"])

    plan = db.execute("EXPLAIN (FORMAT JSON) " + PLAN_SQL).fetchone()[1]
    (LOCAL / "plan.json").write_text(plan, encoding="utf8")
    nodes = list(visit(json.loads(plan)))
    scan = next(n["extra_info"] for n in nodes if "PARQUET" in n["name"])
    check(
        scan.get("Scanning Files") == "1/30"
        and set(scan["Projections"]) == {"cell_id", "current_ka"}
        and all(k in str(scan["Filters"]) for k in ("in_grid", "current_ka"))
        and any("GROUP_BY" in n["name"] for n in nodes),
        "执行计划未满足分区、列或下推要求",
    )
    check(db.execute(PLAN_SQL).fetchone() is not None, "过滤示例无结果")
    check(
        db.execute("""SELECT count(*) FROM line_events WHERE line_id='FDR-05'
        AND time >= TIMESTAMP '2026-06-01' AND time < TIMESTAMP '2026-07-01'""").fetchone()[0]
        > 0,
        "线路查询失败",
    )
    return dict(scan=scan, operators=[n["name"] for n in nodes])


def verify_splits(masks, declared):
    check(declared == split_summary(), "划分元数据变化")
    for name, (lo, hi) in training_ranges().items():
        mask = masks[name]
        check(
            mask.shape == (2784,) and np.array_equal(np.flatnonzero(mask), np.arange(lo, hi)),
            f"{name} 起报掩码错误",
        )
        check(hi - 1 + 96 <= declared["raw_boundaries_half_open"][name][1], "标签跨段")
    return declared
