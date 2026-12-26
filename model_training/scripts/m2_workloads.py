"""Issue 7. All engines return the same dense count and absolute-current fields."""

from datetime import datetime, timedelta
from itertools import groupby
from statistics import median
from time import perf_counter

import duckdb
import numpy as np
import pandas as pd
import polars as pl
import pyarrow as pa
from source_checks import CELLS, check, compare_grid

START = datetime(2026, 6, 1)
DAY = datetime(2026, 6, 15)
COLUMNS = ["time", "cell_id", "current_ka", "in_grid"]
WINDOW = timedelta(minutes=15)


def dense(t, cell, n, peak, minutes=15):
    shape = (30 * 1440 // minutes, CELLS)
    check(
        len(n)
        and np.min(t) >= 0
        and np.max(t) < shape[0]
        and np.min(cell) >= 0
        and np.max(cell) < CELLS,
        "聚合时间或格点越界",
    )
    counts = np.zeros(shape, dtype=np.uint32)
    peaks = np.zeros(shape, dtype=np.float32)
    counts[t, cell] = n
    peaks[t, cell] = peak
    return counts, peaks


def sql_grid(db, table="points", minutes=15):
    check(table in ("points", "amplified") and minutes in (5, 15, 30), "不支持的表或分辨率")
    rows = db.execute(f"""
        SELECT floor(epoch(time - TIMESTAMP '2026-06-01') / {minutes * 60})::INT AS frame,
               cell_id, count(*) AS n, max(abs(current_ka)) AS peak
        FROM {table} WHERE in_grid = 1 GROUP BY 1,2
    """).fetchnumpy()
    return dense(*(rows[k] for k in ("frame", "cell_id", "n", "peak")), minutes=minutes)


def pandas_grid(path, compressed):
    if compressed:
        data = pd.read_csv(
            path, compression="gzip", usecols=COLUMNS, parse_dates=["time"], date_format="ISO8601"
        )
    else:
        data = pd.read_parquet(path, columns=COLUMNS, engine="pyarrow")
    data = data.loc[data.in_grid == 1].copy()
    data["frame"] = (data.time - START) // pd.Timedelta(WINDOW)
    data["peak"] = data.current_ka.abs()
    agg = data.groupby(["frame", "cell_id"], sort=False).peak.agg(["size", "max"]).reset_index()
    return dense(*(agg[k].to_numpy() for k in ("frame", "cell_id", "size", "max")))


def polars_grid(pattern):
    groups = (
        pl.scan_parquet(pattern, hive_partitioning=True)
        .select(COLUMNS)
        .filter(pl.col("in_grid") == 1)
        .with_columns(((pl.col("time") - START).dt.total_seconds() // 900).alias("frame"))
        .group_by("frame", "cell_id")
        .agg(pl.len().alias("n"), pl.col("current_ka").abs().max().alias("peak"))
        .collect()
    )
    return dense(*(groups[k].to_numpy() for k in ("frame", "cell_id", "n", "peak")))


def compare(result, reference, factor=1):
    for field, got, expected in zip(("次数", "峰值"), result, reference, strict=True):
        if field == "次数" and factor != 1:
            expected = expected * factor
        try:
            compare_grid(got.reshape(-1, 65, 71), expected.reshape(-1, 65, 71))
        except ValueError as exc:
            raise ValueError(field + str(exc)) from exc


def timed(fn):
    start = perf_counter()
    result = fn()
    return result, round((perf_counter() - start) * 1000, 3)


def summary(times):
    return dict(ms=times, median_ms=median(times))


def benchmark(db, folder, gz, reference):
    check(
        db.execute("SELECT current_setting('threads')").fetchone()[0] == 4
        and pl.thread_pool_size() == pa.cpu_count() == pa.io_thread_count() == 4,
        "请在新进程中使用 4 线程运行",
    )
    tasks = {
        "pandas gzip CSV": lambda: pandas_grid(gz, True),
        "pandas Parquet": lambda: pandas_grid(folder, False),
        "DuckDB Parquet": lambda: sql_grid(db),
        "Polars Parquet": lambda: polars_grid(str(folder / "date=*" / "*.parquet")),
    }
    times = {name: [] for name in tasks}
    names = list(tasks)
    for turn in range(3):
        for name in names[turn:] + names[:turn]:
            got, ms = timed(tasks[name])
            compare(got, reference)
            times[name].append(ms)
            del got
    return {name: summary(v) for name, v in times.items()}


def stress(pattern, scratch, reference, factor):
    check(factor in (10, 50), "仅允许 10× / 50× 压测")
    build, scan = [], []
    # No persistent amplified table or model input. DuckDB may spill only under scratch.
    with duckdb.connect(
        config={"threads": 4, "temp_directory": str(scratch), "memory_limit": "4GB"}
    ) as db:
        db.read_parquet(str(pattern), hive_partitioning=True).create_view("original")
        for _ in range(3):
            _, ms = timed(
                lambda: db.execute(f"""
                CREATE TEMP TABLE amplified AS SELECT original.*, i AS replica
                FROM original CROSS JOIN range({factor}) r(i)
            """)
            )
            build.append(ms)
            size = db.execute("SELECT count(*) FROM amplified").fetchone()[0]
            check(size == 378741 * factor, "压测总行数不一致")
            got, ms = timed(lambda: sql_grid(db, "amplified"))
            scan.append(ms)
            compare(got, reference, factor)
            inside = int(got[0].sum())
            check(inside == 372914 * factor, "放大入格数不符")
            del got
            db.execute("DROP TABLE amplified")
    return dict(
        rows=size,
        in_grid=inside,
        build=summary(build),
        aggregate=summary(scan),
        count_differences=0,
        peak_differences=0,
    )


class Windows:
    """Close windows when their exclusive end is at or before the prior watermark."""

    def __init__(self):
        self.watermark = DAY - WINDOW
        self.active = {}
        self.final = (np.zeros((96, CELLS), np.uint32), np.zeros((96, CELLS), np.float32))
        self.dropped = self.accepted = self.batches = 0

    def advance(self, watermark):
        self.watermark = max(self.watermark, watermark)
        for slot in list(self.active):
            if DAY + (slot + 1) * WINDOW <= self.watermark:
                for cell, (n, peak) in self.active.pop(slot).items():
                    self.final[0][slot, cell] = n
                    self.final[1][slot, cell] = peak

    def ingest(self, batch):
        check(bool(batch), "空批次")
        self.batches += 1
        for at, cell, current in batch:
            slot = (at - DAY) // WINDOW
            check(0 <= slot < 96 and 0 <= cell < CELLS and np.isfinite(current), "事件越界")
            if DAY + (slot + 1) * WINDOW <= self.watermark:
                self.dropped += 1
                continue
            cells = self.active.setdefault(slot, {})
            n, peak = cells.get(cell, (0, 0.0))
            cells[cell] = (n + 1, max(peak, abs(current)))
            self.accepted += 1
        self.advance(max(row[0] for row in batch) - WINDOW)


def microbatch(db, reference):
    events = db.execute("""
        SELECT time, cell_id, current_ka FROM points
        WHERE date = DATE '2026-06-15' AND in_grid = 1 ORDER BY time, cell_id
    """).fetchall()
    check(len(events) == 12076, "6 月 15 日入格点数不符")
    stream = Windows()
    for _, rows in groupby(events, lambda row: row[0].replace(second=0, microsecond=0)):
        stream.ingest(list(rows))
    check(
        (stream.batches, stream.accepted, stream.dropped) == (566, 12076, 0),
        "分钟批次或正常接收数异常",
    )
    before = stream.watermark
    # Inject the earliest event again before end-of-input, while the watermark is live.
    stream.ingest([events[0]])
    check(stream.dropped == 1 and stream.accepted == 12076, "迟到事件未丢弃")
    stream.advance(DAY + timedelta(days=1))
    compare(stream.final, tuple(x[14 * 96 : 15 * 96] for x in reference))
    return dict(
        events=stream.accepted,
        batches=stream.batches - 1,
        late_injected=1,
        dropped=stream.dropped,
        late_time=events[0][0].isoformat(),
        watermark=before.isoformat(),
        windows=96,
        compared=96 * CELLS,
        count_differences=0,
        peak_differences=0,
    )
