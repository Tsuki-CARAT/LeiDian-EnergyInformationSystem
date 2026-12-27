"""Small local dashboard views. The publication index is for navigation only."""

import csv
from datetime import datetime

import polars as pl
from fastapi import APIRouter, Response

from agent import local_forecasts as forecasts
from agent import local_observations as local
from agent import monthly
from agent.data_provider import (
    LOCAL,
    ROOT,
    STEP,
    DataError,
    data_dir,
    data_source,
    observations,
    read_json,
)
from realtime.observations import ObservationDataError, observation_provider

router = APIRouter(prefix="/api/dashboard")


def require_local():
    if data_source() != "local":
        raise DataError("大屏需要本地数据，请使用 scripts.serve_dashboard 启动。")


def line_paths(source):
    # The CSV file order is not the line topology. Keep repeated cells for co-located towers.
    manifest = read_json(local.MANIFEST)
    towers = local.read_table(
        data_dir(),
        local.TOWERS,
        {"line_id": pl.String, "sequence": pl.Int64, "cell_id": pl.Int64},
        manifest,
    ).sort(["line_id", "sequence"])
    info = local.read_table(
        data_dir(),
        local.LINES,
        {"line_id": pl.String, "voltage_kv": pl.Float64, "historical_fault_count": pl.Int64},
        manifest,
    )
    paths = []
    for key, voltage, faults in info.iter_rows():
        cells = towers.filter(pl.col("line_id") == key)["cell_id"].to_list()
        if sorted(cells) != sorted(source.line(key)["cells"]):
            raise DataError("线路与格点映射不一致。")
        paths.append(dict(id=key, kv=voltage, faults=faults, towers=cells))
    return paths


def forecast_ranges():
    """Group only consecutive indexed origins. Each selection still calls load_entry."""
    directory = forecasts.root()
    if directory is None:
        return []
    if monthly.enabled(directory):
        return list(monthly.ranges(directory))
    ranges = []
    for (dt, product, head), item in sorted(
        forecasts.catalog(directory).items(), key=lambda pair: (pair[0][1:], pair[0][0])
    ):
        if item.identity.stage != "frozen":
            continue
        if not ranges or (
            ranges[-1]["product"],
            ranges[-1]["head"],
            ranges[-1]["end_exclusive"],
        ) != (product, head, dt.isoformat()):
            ranges.append(
                dict(product=product, head=head, start=dt.isoformat(), frames=0, stage="frozen")
            )
        ranges[-1].update(frames=ranges[-1]["frames"] + 1, end_exclusive=(dt + STEP).isoformat())
    return ranges


def evaluation():
    report = ROOT / "model_training/results/eval_report.md"
    try:
        with report.open(encoding="utf-8") as stream:
            rows = csv.reader(stream, delimiter="|")
            return [
                [v.strip() for v in row[1:7]]
                for row in rows
                if len(row) == 12 and row[1].strip() in {"1h × 24", "3h × 8", "1h & 3h"}
            ]
    except OSError:
        return []


@router.get("/catalog")
def catalog(response: Response):
    require_local()
    response.headers["Cache-Control"] = "no-store"
    source = observations()
    try:
        ranges, problem = forecast_ranges(), ""
    except DataError as exc:
        ranges, problem = [], str(exc)
    return dict(
        ok=True,
        data=dict(
            is_mock=False,
            version=source.version,
            lines=line_paths(source),
            line_ids=list(source.lines),
            evaluation=evaluation(),
            time=dict(start=source.start.isoformat(), end_exclusive=source.end.isoformat()),
            forecast_ranges=ranges,
            frame_counts=monthly.frame_counts(source) if monthly.enabled(forecasts.root()) else None,
            forecast_error=problem,
        ),
    )


@router.get("/day")
def day_view(day: str, response: Response):
    require_local()
    response.headers["Cache-Control"] = "no-store"
    try:
        source = observation_provider()
        start = source.validate_day(day)
        frames, outside = [], []
        for i in range(96):
            window = source.frame(start + i * STEP)
            frames.append(
                [
                    [
                        e["cell_id"],
                        e["current_ka"],
                        datetime.fromisoformat(e["event_time"].replace("Z", "+00:00"))
                        .astimezone(LOCAL)
                        .isoformat(timespec="milliseconds")[11:23],
                    ]
                    for e in window["events"]
                    if e["in_grid"]
                ]
            )
            outside.append(window["summary"]["out_of_grid_count"])
        source.check_snapshot()
        return dict(
            ok=True,
            day=day,
            version=source.capabilities()["data_version"],
            frames=frames,
            outside=outside,
        )
    except ObservationDataError as exc:
        raise DataError(str(exc)) from None
