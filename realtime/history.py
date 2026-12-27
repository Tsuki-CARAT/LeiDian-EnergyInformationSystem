"""Assemble one local history frame. Forecast and observation never substitute for one another."""

from agent import local_forecasts
from agent.data_provider import DataError, ToolInputError, parse_time
from realtime.observations import COLS, ROWS


def observation_grids(events):
    """Row 0 is south. Keep an empty cell distinct from a measured zero current."""
    count = [[0] * COLS for _ in range(ROWS)]
    peak = [[None] * COLS for _ in range(ROWS)]
    for event in events:
        if event["in_grid"]:
            r, c = event["row"], event["col"]
            count[r][c] += 1
            value = event["current_ka"]
            if value is not None:
                peak[r][c] = max(peak[r][c] or 0, abs(value))
    return {"count": count, "max_abs_current_ka": peak}


def assemble(source, day, index, selection):
    """Called in a worker. Recheck the snapshot after potentially slow forecast I/O."""
    source.check_snapshot()
    observation = source.day_frame(day, index)
    if selection is None:  # Keep the observation-only v2 contract intact.
        return observation, {}
    observation["source"].pop("source_directory", None)
    observation["grids"] = observation_grids(observation["events"])
    when = observation["frame_time"]
    try:
        forecast = local_forecasts.dashboard(when, selection)
        meta = forecast["meta"]
        if (
            meta["is_mock"]
            or parse_time(meta["frame_time"]) != parse_time(when)
            or meta["data_version"] != observation["source"]["data_version"]
            or any(meta[k] != v for k, v in selection.items())
        ):
            raise DataError("预测与观测的起报时刻、版本或预测头不一致。")
        error = None
    except (DataError, ToolInputError) as exc:
        forecast, error = None, str(exc)
    source.check_snapshot()
    return observation, dict(
        selection=selection,
        forecast=forecast,
        forecast_status="available" if forecast else "unavailable",
        forecast_error=error,
        clear_forecast=forecast is None,
    )
