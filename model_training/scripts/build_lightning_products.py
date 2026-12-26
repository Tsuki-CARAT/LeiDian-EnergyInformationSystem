#!/usr/bin/env python3
"""Rebuild the 15-minute lightning grid and the exact task-book labels.

Only aggregate counts and packed binary labels are written. Raw points stay at
their input path. The resulting NPZ must be kept outside public Git history.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import platform
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lei_dian_contract import GRID_COLS, GRID_ROWS, cell_id  # noqa: E402
from taskbook_split import split_summary  # noqa: E402

START = datetime(2026, 6, 1, 0, 0, 0)
FRAME_MINUTES = 15
FRAME_COUNT = 30 * 24 * 4
HORIZON_FRAMES = 96
LABEL_START_COUNT = FRAME_COUNT - HORIZON_FRAMES


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def aggregate_lightning(path: Path) -> tuple[np.ndarray, np.ndarray, dict]:
    counts = np.zeros((FRAME_COUNT, GRID_ROWS, GRID_COLS), dtype=np.uint32)
    max_abs_current = np.zeros((FRAME_COUNT, GRID_ROWS, GRID_COLS), dtype=np.float32)
    rows_total = 0
    rows_in_grid = 0
    rows_outside_time = 0
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"time", "row", "col", "cell_id", "in_grid", "current_ka"}
        missing = sorted(required - set(reader.fieldnames or []))
        if missing:
            raise ValueError(f"lightning CSV is missing required columns: {missing}")
        for record in reader:
            rows_total += 1
            if (record.get("in_grid") or "").strip() != "1":
                continue
            rows_in_grid += 1
            row, col = int(record["row"]), int(record["col"])
            index = cell_id(row, col)
            if int(record["cell_id"]) != index:
                raise ValueError(f"cell_id formula mismatch at source row {rows_total}")
            event_time = datetime.fromisoformat(record["time"].strip())
            minute_index = int((event_time - START).total_seconds() // (FRAME_MINUTES * 60))
            if not 0 <= minute_index < FRAME_COUNT:
                rows_outside_time += 1
                continue
            counts[minute_index, row, col] += 1
            current_magnitude = abs(float(record["current_ka"]))
            if current_magnitude > max_abs_current[minute_index, row, col]:
                max_abs_current[minute_index, row, col] = current_magnitude
    metadata = {
        "source_file": path.name,
        "source_sha256": file_sha256(path),
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
        "source_rows": rows_total,
        "in_grid_rows": rows_in_grid,
        "outside_virtual_time_rows": rows_outside_time,
        "aggregated_count": int(counts.sum()),
        "frame_count": FRAME_COUNT,
        "frame_start": START.isoformat(),
        "frame_end": (START + timedelta(minutes=FRAME_MINUTES * (FRAME_COUNT - 1))).isoformat(),
        "grid_shape": [GRID_ROWS, GRID_COLS],
        "resolution_km": 2,
        "cell_id_formula": "row * 71 + col",
        "aggregation": "in_grid=1 points floored to 15-minute event-time frame; count and max abs(current_ka) per cell",
    }
    return counts, max_abs_current, metadata


def pack_cells(values: np.ndarray) -> np.ndarray:
    return np.packbits(values.reshape(values.shape[0], -1), axis=1, bitorder="little")


def build_product_labels(counts: np.ndarray) -> dict[str, np.ndarray]:
    if counts.shape != (FRAME_COUNT, GRID_ROWS, GRID_COLS):
        raise ValueError(f"expected counts shape {(FRAME_COUNT, GRID_ROWS, GRID_COLS)}, got {counts.shape}")
    valid_starts = LABEL_START_COUNT
    one_hour_windows = np.lib.stride_tricks.sliding_window_view(counts, 4, axis=0)
    three_hour_windows = np.lib.stride_tricks.sliding_window_view(counts, 12, axis=0)
    labels_1h24 = np.empty((24, valid_starts, (GRID_ROWS * GRID_COLS + 7) // 8), dtype=np.uint8)
    labels_3h8 = np.empty((8, valid_starts, (GRID_ROWS * GRID_COLS + 7) // 8), dtype=np.uint8)
    for head in range(24):
        values = np.any(one_hour_windows[head * 4 : head * 4 + valid_starts] > 0, axis=-1)
        labels_1h24[head] = pack_cells(values)
    for head in range(8):
        values = np.any(three_hour_windows[head * 12 : head * 12 + valid_starts] > 0, axis=-1)
        labels_3h8[head] = pack_cells(values)
    joint_head0 = np.any(one_hour_windows[:valid_starts] > 0, axis=-1)
    joint_head1 = np.any(three_hour_windows[:valid_starts] > 0, axis=-1)
    labels_1h3h = np.stack((pack_cells(joint_head0), pack_cells(joint_head1)), axis=0)
    return {
        "labels_1h_24_packed": labels_1h24,
        "labels_3h_8_packed": labels_3h8,
        "labels_1h_3h_packed": labels_1h3h,
    }


def summarize_label_rates(labels: dict[str, np.ndarray]) -> dict:
    ranges = split_summary()["leakage_safe_start_ranges_half_open"]
    summary = {}
    for product, key in (
        ("1h_24", "labels_1h_24_packed"),
        ("3h_8", "labels_3h_8_packed"),
        ("1h_3h", "labels_1h_3h_packed"),
    ):
        heads = []
        for head_index, packed in enumerate(labels[key]):
            unpacked = np.unpackbits(packed, axis=1, count=GRID_ROWS * GRID_COLS, bitorder="little")
            split_rates = {
                name: float(unpacked[start:end].mean()) if end > start else None
                for name, (start, end) in ranges.items()
            }
            heads.append({
                "head": head_index + 1,
                "all_candidate_positive_cell_rate": float(unpacked.mean()),
                "all_valid_start_positive_cell_rate": float(np.mean(
                    np.concatenate([unpacked[a:b] for a, b in ranges.values()]))),
                "leakage_safe_split_positive_cell_rate": split_rates,
            })
        summary[product] = heads
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lightning-csv", required=True, help="local lightning_points_202606.csv")
    parser.add_argument("--output-npz", required=True, help="write derived data outside the repository")
    args = parser.parse_args()
    source = Path(args.lightning_csv)
    destination = Path(args.output_npz)
    try:
        counts, max_current, metadata = aggregate_lightning(source)
        if metadata["in_grid_rows"] != metadata["aggregated_count"]:
            raise ValueError("some in-grid points were not aggregated into the virtual month")
        labels = build_product_labels(counts)
        label_rates = summarize_label_rates(labels)
        frame_times = np.array(
            [(START + timedelta(minutes=FRAME_MINUTES * index)).isoformat() + "+08:00" for index in range(FRAME_COUNT)],
            dtype="U25",
        )
        metadata.update({
            "candidate_start_frames": LABEL_START_COUNT,
            "valid_start_frames": split_summary()["effective_origin_count"],
            "dropped_tail_start_frames": HORIZON_FRAMES,
            "label_definitions": {
                "1h_24": "24 heads, each any lightning count over its consecutive 4 future frames",
                "3h_8": "8 heads, each any lightning count over its consecutive 12 future frames",
                "1h_3h": "head0 any count over first 4 frames; head1 any count over first 12 frames",
                "origin": "t; labels include frame t exactly as specified in the course task book",
                "packed_bit_order": "little; unpack with count=4615",
            },
            "positive_cell_rate_by_head": label_rates,
            "split_reference": split_summary(),
        })
        destination.parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            destination,
            frame_times=frame_times,
            lightning_count=counts,
            max_abs_current_ka=max_current,
            **labels,
            metadata_json=np.array(json.dumps(metadata, ensure_ascii=False)),
        )
        report_path = destination.with_suffix(destination.suffix + ".manifest.json")
        report_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({
            "ok": True,
            "output_npz": str(destination),
            "manifest": str(report_path),
            "aggregated_count": metadata["aggregated_count"],
            "frame_count": metadata["frame_count"],
            "valid_start_frames": metadata["valid_start_frames"],
            "candidate_start_frames": LABEL_START_COUNT,
            "label_shapes_packed": {key: list(value.shape) for key, value in labels.items()},
        }, ensure_ascii=False, indent=2))
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
