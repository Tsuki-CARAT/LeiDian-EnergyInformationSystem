"""Chronological frame boundaries transcribed from the course task book."""

FRAME_COUNT = 2880
MAX_HORIZON_FRAMES = 96
RAW_SEGMENT_COUNTS = {"train": 2006, "validation": 429, "test": 431}
RAW_SEGMENT_SUM = sum(RAW_SEGMENT_COUNTS.values())
BOUNDARIES = {
    "train": (0, 2006),
    "validation": (2006, 2435),
    "test": (2435, 2866),
    "unassigned": (2866, FRAME_COUNT),
}


def leakage_safe_start_ranges():
    """Keep each sample's complete 96-frame target window inside its segment."""
    return {
        name: (start, max(start, end - MAX_HORIZON_FRAMES + 1))
        for name, (start, end) in BOUNDARIES.items()
        if name != "unassigned"
    }


def split_summary():
    labels = leakage_safe_start_ranges()
    safe = training_ranges()
    return {
        "history_frames": HISTORY,
        "label_only_ranges_half_open": {name: list(bounds) for name, bounds in labels.items()},
        "label_only_counts": {name: end - start for name, (start, end) in labels.items()},
        "effective_origin_count": sum(end - start for start, end in safe.values()),
        "raw_segment_counts_from_task_book": RAW_SEGMENT_COUNTS,
        "raw_segment_sum": RAW_SEGMENT_SUM,
        "full_month_frames": FRAME_COUNT,
        "unassigned_frames": FRAME_COUNT - RAW_SEGMENT_SUM,
        "raw_boundaries_half_open": {name: list(bounds) for name, bounds in BOUNDARIES.items()},
        "leakage_safe_start_ranges_half_open": {name: list(bounds) for name, bounds in safe.items()},
        "leakage_safe_start_counts": {name: end - start for name, (start, end) in safe.items()},
        "policy": "chronological; require 24 past frames and a 96-frame target inside the split",
    }


HISTORY = 24  # 6 hours before the origin


def training_ranges():
    """Observations before a split are available, labels must stay within it."""
    return {name: (max(HISTORY, first), stop)
            for name, (first, stop) in leakage_safe_start_ranges().items()}
