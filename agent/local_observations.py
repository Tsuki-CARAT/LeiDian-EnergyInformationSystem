"""Read only the three local v2 CSVs needed by M6, independent of model training."""

import hashlib
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import polars as pl

from agent.data_provider import DAY, HISTORY_END, LOCAL, ROOT, DataError, ToolInputError, read_json

POINTS = "lightning_points_202606.csv"
LINES = "lines.csv"
TOWERS = "towers.csv"
MANIFEST = ROOT / "model_training/csv_v2_sha256.json"
FILES = (POINTS, LINES, TOWERS)


def read_table(root, name, columns, manifest):
    """Verify exactly the bytes parsed. Accept Windows line endings as in M1."""
    try:
        raw = (root / name).read_bytes()
        if hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest() != manifest[name]:
            raise DataError(f"{name} 校验失败，请核对本地教学包版本。")
        table = pl.read_csv(raw, columns=list(columns), schema_overrides=columns)
        if table.is_empty() or any(table.null_count().row(0)):
            raise ValueError
        return table
    except (OSError, ValueError, KeyError, TypeError, pl.exceptions.PolarsError):
        raise DataError(f"数据不可用，请检查 {name} 是否存在、缺列或有无效值。") from None


def check_cells(table, row, col, filename):
    if table.filter(
        ~pl.col(row).is_between(0, 64)
        | ~pl.col(col).is_between(0, 70)
        | (pl.col("cell_id") != pl.col(row) * 71 + pl.col(col))
    ).height:
        raise DataError(f"{filename} 入格坐标与格点编号不符。")


class LocalObservations:
    """Verified June observations. Calendar bounds include windows without events."""

    start = DAY
    end = HISTORY_END
    is_mock = False
    sources = FILES
    product = None
    version = "csv-v2-202606"

    def __init__(self, root: Path):
        manifest = read_json(MANIFEST)
        lines = read_table(root, LINES, {"line_id": pl.String, "tower_count": pl.Int64}, manifest)
        towers = read_table(
            root,
            TOWERS,
            {
                "tower_id": pl.String,
                "line_id": pl.String,
                "grid_row": pl.Int64,
                "grid_col": pl.Int64,
                "cell_id": pl.Int64,
                "in_grid": pl.Int64,
            },
            manifest,
        )
        check_cells(towers, "grid_row", "grid_col", TOWERS)
        if towers["tower_id"].n_unique() != towers.height or (towers["in_grid"] != 1).any():
            raise DataError("杆塔编号重复或杆塔未入格。")
        self.lines = {}
        for line in lines.iter_rows(named=True):
            key = line["line_id"]
            cells = towers.filter(pl.col("line_id") == key)["cell_id"].to_list()
            if key in self.lines or not cells or len(cells) != line["tower_count"]:
                raise DataError("线路台账与杆塔数量不一致。")
            self.lines[key] = dict(cells=tuple(cells))
        if set(towers["line_id"]) != set(self.lines):
            raise DataError("杆塔与线路台账关联失败。")

        events = read_table(
            root,
            POINTS,
            {
                "time": pl.String,
                "current_ka": pl.Float64,
                "in_grid": pl.Int64,
                "cell_id": pl.Int64,
                "row": pl.Int64,
                "col": pl.Int64,
            },
            manifest,
        )
        try:
            events = events.with_columns(
                pl.col("time").str.to_datetime("%Y-%m-%d %H:%M:%S%.f", time_unit="us")
            )
        except pl.exceptions.PolarsError:
            raise DataError("落雷事件时间格式错误。") from None
        if events.filter(
            ~pl.col("in_grid").is_in([0, 1])
            | ~pl.col("current_ka").is_finite()
            | ~pl.col("time").is_between(
                self.start.replace(tzinfo=None), self.end.replace(tzinfo=None), closed="left"
            )
        ).height:
            raise DataError("落雷事件时间、入格标记或电流无效。")
        self._events = events.filter(pl.col("in_grid") == 1).sort("time")
        check_cells(self._events, "row", "col", POINTS)

    def line(self, line_id: str):
        if line_id not in self.lines:
            raise ToolInputError("未知线路，请使用本地台账中的线路编号。")
        return self.lines[line_id]

    def corridor_history(self, line_id, end, start=None):
        """Summarise only the available June archive preceding this decision."""
        cells = set(self.line(line_id)["cells"])
        scope = self._events.filter(
            (pl.col("time") < end.replace(tzinfo=None)) & pl.col("cell_id").is_in(list(cells))
        )
        if start is not None:
            scope = scope.filter(pl.col("time") >= start.replace(tzinfo=None))
        counts = scope.group_by("cell_id").len().sort(["len", "cell_id"], descending=[True, False])
        return dict(
            total=scope.height,
            active=counts.height,
            peak=counts["cell_id"][0] if counts.height else None,
            peak_count=counts["len"][0] if counts.height else 0,
        )

    def events(self, start: datetime, end: datetime):
        """Yield only the requested slice, preserving duplicate strokes and milliseconds."""
        times = self._events["time"]
        lo, hi = (
            times.search_sorted(dt.astimezone(LOCAL).replace(tzinfo=None), side="left")
            for dt in (start, end)
        )
        for row in self._events.slice(lo, hi - lo).iter_rows(named=True):
            row["event_time"] = row.pop("time").replace(tzinfo=LOCAL)
            yield row


def _signature(root):
    try:
        paths = [MANIFEST, *(root / name for name in FILES)]
        stats = (path.stat() for path in paths)
        return tuple((s.st_size, s.st_mtime_ns, s.st_ino) for s in stats)
    except OSError:
        raise DataError("数据不可用，请检查本地落雷、线路、杆塔文件及版本清单。") from None


@lru_cache(maxsize=1)
def _snapshot(root, signature):
    src = LocalObservations(root)
    if signature != _signature(root):
        raise DataError("数据文件在读取期间发生变化，请重新查询。")
    return src


def load_local(root: Path) -> LocalObservations:
    return _snapshot(root, _signature(root))
