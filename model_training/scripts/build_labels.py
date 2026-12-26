#!/usr/bin/env python3
"""Prototype configurable label builder for custom data adapters.

Forecast windows are read from an explicit JSON config so project-specific
interpretations of the product names are never silently guessed.
For the course task-book's exact 24/8/2-head labels, use
build_lightning_products.py.
"""

from __future__ import annotations

import argparse
import bisect
import csv
import hashlib
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lei_dian_contract import GRID_COLS, GRID_ROWS, PRODUCTS, cell_id, validate_frame_time  # noqa: E402


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError(f"timestamp must include a timezone: {value!r}")
    return parsed.astimezone(timezone.utc)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", required=True, help="CSV rows with one frame_time,row,col sample each")
    parser.add_argument("--events", required=True, help="CSV lightning events with event_time,row,col")
    parser.add_argument("--config", required=True, help="JSON column mapping and product forecast windows")
    parser.add_argument("--output", required=True, help="write labeled CSV to a local path outside the repository")
    args = parser.parse_args()
    samples_path, events_path, config_path = map(Path, (args.samples, args.events, args.config))
    config = json.loads(config_path.read_text(encoding="utf-8"))
    sample_cfg = config.get("samples", {})
    event_cfg = config.get("events", {})
    products = config.get("products", {})
    if set(products) != set(PRODUCTS):
        parser.error(f"config products must be exactly {list(PRODUCTS)}")
    for product, window in products.items():
        start, end = window.get("start_minutes"), window.get("end_minutes")
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or start < 0 or end <= start:
            parser.error(f"{product} requires 0 <= start_minutes < end_minutes")

    sample_time_col = sample_cfg.get("time_column", "frame_time")
    sample_row_col = sample_cfg.get("row_column", "row")
    sample_col_col = sample_cfg.get("col_column", "col")
    event_time_col = event_cfg.get("time_column", "event_time")
    event_row_col = event_cfg.get("row_column", "row")
    event_col_col = event_cfg.get("col_column", "col")
    events_by_cell = defaultdict(list)
    try:
        with events_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            needed = (event_time_col, event_row_col, event_col_col)
            missing = [name for name in needed if name not in (reader.fieldnames or [])]
            if missing:
                parser.error(f"event columns missing: {missing}")
            for record in reader:
                row, col = int(record[event_row_col]), int(record[event_col_col])
                events_by_cell[cell_id(row, col)].append(parse_time(record[event_time_col]))
        for times in events_by_cell.values():
            times.sort()
        with samples_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            needed = (sample_time_col, sample_row_col, sample_col_col)
            missing = [name for name in needed if name not in fields]
            if missing:
                parser.error(f"sample columns missing: {missing}")
            output = Path(args.output)
            output.parent.mkdir(parents=True, exist_ok=True)
            label_columns = {product: f"label_{product}" for product in PRODUCTS}
            out_fields = [*fields, *label_columns.values()]
            sample_count = 0
            with output.open("w", encoding="utf-8-sig", newline="") as target:
                writer = csv.DictWriter(target, fieldnames=out_fields)
                writer.writeheader()
                for record in reader:
                    row, col = int(record[sample_row_col]), int(record[sample_col_col])
                    key = cell_id(row, col)
                    frame_time = parse_time(validate_frame_time(record[sample_time_col]))
                    cell_events = events_by_cell.get(key, [])
                    labelled = dict(record)
                    for product, window in products.items():
                        start = frame_time + timedelta(minutes=window["start_minutes"])
                        end = frame_time + timedelta(minutes=window["end_minutes"])
                        first = bisect.bisect_right(cell_events, start)
                        next_after_end = bisect.bisect_right(cell_events, end)
                        labelled[label_columns[product]] = int(first < next_after_end)
                    writer.writerow(labelled)
                    sample_count += 1
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(str(error))
    manifest = {
        "samples_sha256": sha256(samples_path),
        "events_sha256": sha256(events_path),
        "config_sha256": sha256(config_path),
        "samples": sample_count,
        "grid": {"rows": GRID_ROWS, "cols": GRID_COLS, "cell_id_formula": "row * 71 + col"},
        "label_columns": {product: f"label_{product}" for product in PRODUCTS},
        "window_semantics": "(frame_time + start_minutes, frame_time + end_minutes], same grid cell",
        "products": products,
        "output": str(output),
        "warning": "Confirm product windows and same-cell matching against the task book and data dictionary before interpreting labels as the required targets.",
    }
    manifest_path = output.with_suffix(output.suffix + ".manifest.json")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "samples": sample_count, "output": str(output), "manifest": str(manifest_path)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

