"""Read-only #33 post-event comparisons. Never run this from a prediction tool."""

import hashlib
import json
from bisect import bisect_right
from collections import Counter

from agent import local_forecasts as forecasts
from agent import monthly
from agent.data_provider import DAY, STEP, DataError, observations
from agent.local_observations import POINTS

# Display bands from #11 are independent of the frozen per-head detection threshold.
BINS = {
    "probability": [0.20, 0.35, 0.50],
    "conditional_count": [2, 5, 10],
    "conditional_peak_ka": [10, 30, 60],
}


def metrics(probs, counts, threshold):
    tp = fp = fn = tn = 0
    for p, n in zip(probs, counts, strict=True):
        if p >= threshold:
            if n:
                tp += 1
            else:
                fp += 1
        elif n:
            fn += 1
        else:
            tn += 1
    return dict(
        tp=tp,
        fp=fp,
        fn=fn,
        tn=tn,
        POD=tp / (tp + fn) if tp + fn else None,
        FAR=fp / (tp + fp) if tp + fp else None,
        CSI=tp / (tp + fp + fn) if tp + fp + fn else None,
    )


def matrix(values):
    return [values[i : i + 71] for i in range(0, len(values), 71)]


def compare_events(points, start, end):
    """Match the observed point multiset to the verified CSV, including duplicates."""
    if not isinstance(points, list):
        raise ValueError
    claimed = Counter()
    for point in points:
        if set(point) != {"event_time", "cell_id", "row", "col", "current_ka"}:
            raise ValueError
        t = forecasts.timestamp(point["event_time"])
        r, c, cell, ka = (point[k] for k in ("row", "col", "cell_id", "current_ka"))
        if not (
            all(type(v) is int for v in (r, c, cell))
            and type(ka) in (int, float)
            and 0 <= r < 65
            and 0 <= c < 71
            and cell == r * 71 + c
            and start <= t < end
        ):
            raise DataError("同窗实况的时刻或格点不符。")
        claimed[t, cell, ka] += 1
    counts, peaks = [0] * 4615, [0.0] * 4615
    for event in observations().events(start, end):
        t, cell, ka = (event[k] for k in ("event_time", "cell_id", "current_ka"))
        claimed[t, cell, ka] -= 1
        counts[cell] += 1
        peaks[cell] = max(peaks[cell], forecasts.float32(abs(ka)))
    if any(claimed.values()):
        raise DataError("同窗实况与本地落雷记录不一致。")
    return counts, peaks


def verify_hindcast(directory, time, forecast, expected_digest):
    """Use the completed target window only. Never substitute a partial July window."""
    meta, probs, _, side, sources, frame = monthly.lookup(directory, time, forecast)
    if expected_digest is not None and expected_digest != meta["sidecar_sha256"]:
        raise DataError("预测已更新，请重新加载当前帧再进行同窗对照。")
    start, end = (forecasts.timestamp(meta[k]) for k in ("valid_start", "valid_end"))
    src = observations()
    if not src.start <= start < end <= src.end:
        raise DataError("有效窗超出 6 月实况范围，完整同窗校验不可用。")
    points = []
    counts, peaks = [0] * 4615, [0.0] * 4615
    for e in src.events(start, end):
        cell, ka = e["cell_id"], e["current_ka"]
        counts[cell] += 1
        peaks[cell] = max(peaks[cell], forecasts.float32(abs(ka)))
        points.append(
            dict(
                event_time=e["event_time"].isoformat(),
                cell_id=cell,
                row=e["row"],
                col=e["col"],
                current_ka=ka,
            )
        )
    fields = dict(
        probability=frame["probability_grid"],
        conditional_count=side.conditional_count,
        conditional_peak_ka=side.conditional_peak_ka,
    )
    grades = {
        k: [[bisect_right(BINS[k], v) + 1 for v in row] for row in grid]
        for k, grid in fields.items()
    }
    return dict(
        ok=True,
        source_kind="post_event_verification",
        meta=meta,
        sources=[*sources, POINTS],
        units={"actual_count": "次", "actual_peak_ka": "kA"},
        lightning_points=points,
        grade_lower_bounds=BINS,
        grades=grades,
        actual_count=matrix(counts),
        actual_peak_ka=matrix(peaks),
        metrics=metrics(probs, counts, meta["threshold"]),
    )


def verify_window(time, forecast, expected_digest=None):
    directory = forecasts.root()
    if monthly.enabled(directory):
        return verify_hindcast(directory, time, forecast, expected_digest)
    directory, entry = forecasts.locate(time, forecast)
    if entry.identity.stage != "frozen":
        raise DataError("同窗校验需要 #11 冻结导出，当前不可用。")
    if expected_digest is not None and expected_digest != entry.sidecar_sha256:
        raise DataError("预测已更新，请重新加载当前帧再进行同窗对照。")
    meta, probs, _, side, sources, frame = forecasts.load_entry(directory, entry)
    if side.conditional_count is None or side.conditional_peak_ka is None:
        raise DataError("次数或强度预测不可用，无法核对完整分级。")
    filename = entry.stem + ".verification.json"
    try:
        raw = (directory / filename).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        origin = (forecasts.timestamp(meta["frame_time"]) - DAY) // STEP
        stem = f"{meta['product']}-{origin}-h{meta['head']:02d}-{entry.sidecar_sha256[:16]}-{digest[:12]}"
        if entry.stem != stem:
            raise DataError("同窗校验文件与索引摘要不一致。")
        audit = forecasts.decode(raw)
        if (
            forecasts.Identity.model_validate(audit["identity"]) != entry.identity
            or audit["sidecar_sha256"] != entry.sidecar_sha256
        ):
            raise DataError("同窗校验与预测版本不一致。")
        counts, peaks = compare_events(
            audit["lightning_points"],
            forecasts.timestamp(meta["valid_start"]),
            forecasts.timestamp(meta["valid_end"]),
        )
        fields = dict(
            probability=frame["probability_grid"],
            conditional_count=side.conditional_count,
            conditional_peak_ka=side.conditional_peak_ka,
        )
        grades = {
            name: [[bisect_right(BINS[name], x) + 1 for x in row] for row in field]
            for name, field in fields.items()
        }
        verified = dict(
            grade_lower_bounds=BINS,
            grades=grades,
            actual_count=matrix(counts),
            actual_peak_ka=matrix(peaks),
            metrics=metrics(probs, counts, meta["threshold"]),
        )
        # JSON booleans compare equal to integers in Python. Compare canonical
        # serialization as well so a true/false cell cannot pass as a count.
        if any(
            json.dumps(audit[k], sort_keys=True, allow_nan=False)
            != json.dumps(v, sort_keys=True, allow_nan=False)
            for k, v in verified.items()
        ):
            raise DataError("分级、同窗实况或预测校验指标复算不一致。")
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        raise DataError("同窗校验不可用，请检查配套 verification.json 文件。") from None
    return dict(
        ok=True,
        source_kind="post_event_verification",
        meta=dict(meta, requested_time=time),
        sources=[*sources, filename, POINTS],
        units={"actual_count": "次", "actual_peak_ka": "kA"},
        lightning_points=audit["lightning_points"],
        **verified,
    )
