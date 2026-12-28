"""Reconstruct a lightning observation from the source, without using the tool registry."""

from collections import Counter

from agent.data_provider import STEP, ToolInputError, align, observations, parse_time


def aggregate(start_time, end_time, line_id=None, top_n=5, allow_empty=False):
    src = observations()
    start = parse_time(start_time)
    if not src.start <= start < src.end:
        raise ToolInputError("开始时间越界，请核对可用历史时段。")
    end = parse_time(end_time)
    if end < start or (not allow_empty and end == start):
        raise ToolInputError("结束时间必须晚于开始时间。")
    if end > src.end:
        raise ToolInputError(
            f"结束时间越界。历史观测截至北京时间 {src.end:%Y-%m-%d %H:%M}，请调整截止时刻。"
        )

    cells = set(src.line(line_id)["cells"]) if line_id else None
    first = align(start)
    counts = Counter()
    frames = []
    cur = first
    while start < end and cur < end:
        frames.append(
            dict(
                frame_time=cur.isoformat(),
                count=0,
                max_abs_ka=None,
                positive=None if src.is_mock else 0,
                negative=None if src.is_mock else 0,
            )
        )
        cur += STEP
    polarity = {"positive": None, "negative": None}
    for event in src.events(start, end):
        cell = event["cell_id"]
        if cells is not None and cell not in cells:
            continue
        counts[cell] += 1
        frame = frames[(event["event_time"] - first) // STEP]
        frame["count"] += 1
        if not src.is_mock:
            current = event["current_ka"]
            frame["max_abs_ka"] = max(frame["max_abs_ka"] or 0, abs(current))
            if current:
                sign = "positive" if current > 0 else "negative"
                polarity[sign] = max(polarity[sign] or 0, abs(current))
            frame["positive"] += int(current > 0)
            frame["negative"] += int(current < 0)

    peak = max((f["max_abs_ka"] for f in frames if f["max_abs_ka"] is not None), default=None)
    positive = None if src.is_mock else sum(f["positive"] for f in frames)
    negative = None if src.is_mock else sum(f["negative"] for f in frames)
    best = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:top_n]
    data = dict(
        requested_time=start_time,
        frame_time=first.isoformat(),
        product=src.product,
        is_mock=src.is_mock,
        data_version=src.version,
        line_id=line_id,
        start_time=start.isoformat(),
        end_time=end.isoformat(),
        total_strokes=counts.total(),
        active_cells=len(counts),
        max_current_ka=peak,
        current_unit="kA",
        positive=positive,
        negative=negative,
        frames=frames,
        hotspots=[dict(cell_id=k, count=v) for k, v in best],
    )
    if not src.is_mock:
        data.update(positive_peak_ka=polarity["positive"], negative_peak_ka=polarity["negative"])
    return data, list(src.sources if line_id else src.sources[:1])
