"""Assemble local history frames and keep replay questions on the displayed publication."""

from pydantic import Field, field_validator

from agent import local_forecasts
from agent.data_provider import DataError, ToolInputError, align, parse_time
from agent.evidence import PREDICTIONS
from agent.forecast import Selection
from realtime.observations import COLS, ROWS


class ReplayBinding(Selection):
    """The displayed forecast is independent of the line selected for a follow-up."""

    frame_time: str = Field(max_length=100)
    # Explicit null is a displayed gap. Omission by older clients creates no binding.
    sidecar_sha256: local_forecasts.Digest | None

    @field_validator("frame_time")
    @classmethod
    def canonical_time(cls, value):
        dt = parse_time(value)
        if dt != align(dt):
            raise ValueError("回放起报时刻未对齐。")
        return dt.isoformat()

    def matches(self, when, selection):
        return (
            selection.get("product") == self.product
            and selection.get("head") == self.head
            and bool(when)
            and align(parse_time(when)).isoformat() == self.frame_time
        )

    def check_publication(self):
        """Do not offer a previous replay frame whose publication has changed."""
        forecast = {"product": self.product, "head": self.head}
        try:
            meta = local_forecasts.lookup(self.frame_time, forecast)[0]
        except (DataError, ToolInputError):
            raise DataError("原帧预测版本已不可用，请刷新回放后重新提问。") from None
        self.check_meta(meta)

    def check_meta(self, meta):
        if self.sidecar_sha256 is None or any(
            meta.get(k) != v for k, v in self.model_dump().items()
        ):
            raise DataError("原帧预测版本已变化，请刷新回放后重新提问。")

    def verify(self, item):
        args = item["args"]
        forecast = args.get("forecast") or {}
        if not self.matches(args.get("time"), forecast):
            return
        result = item["result"]
        if result["ok"]:
            meta = result["data"]
        elif self.sidecar_sha256 is None:
            return  # Keep the agent's ordinary missing-forecast/partial response.
        else:
            # Distinguish a withdrawn/corrupt publication from an unrelated tool
            # error (for example an unknown line). Never substitute the new lookup.
            return self.check_publication()
        self.check_meta(meta)


def bind_reply(result, binding):
    """Check actual calls even if the agent stopped without returning a context."""
    context = result["context"]
    when = context.get("time")
    if binding and binding.sidecar_sha256 and context.get("suggested_time"):
        binding.check_publication()
    retained = binding if binding and binding.matches(when, context) else None
    for item in result["trace"]:
        if item["tool"] not in PREDICTIONS:
            continue
        if binding:
            binding.verify(item)
        # Without a displayed digest (legacy clients), or after an explicit
        # change of issue/product/head, pin the first verified publication.
        if not retained and when and item["result"]["ok"]:
            data = item["result"]["data"]
            candidate = ReplayBinding(**{k: data[k] for k in ReplayBinding.model_fields})
            if candidate.matches(when, context):
                retained = candidate
    # A clarification may have no trace yet. Retain the displayed digest anyway.
    if retained:
        context["replay_binding"] = retained.model_dump()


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
