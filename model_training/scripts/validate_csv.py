#!/usr/bin/env python3
"""Profile local CSV files and optionally export one validated 65x71 frame."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lei_dian_contract import GRID_COLS, GRID_ROWS, cell_id, make_frame  # noqa: E402


TIME_FORMATS = (
    None,
    "%Y-%m-%d %H:%M:%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M",
)


def parse_time(value: str) -> datetime | None:
    value = value.strip()
    if not value:
        return None
    for fmt in TIME_FORMATS:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")) if fmt is None else datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def profile_csv(path: Path, timestamp_column: str | None, primary_key: list[str]) -> dict:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        fields = reader.fieldnames or []
        counts = Counter()
        missing = Counter()
        keys = set()
        duplicate_keys = 0
        times = []
        empty_timestamps = 0
        invalid_timestamps = 0
        row_count = 0
        key_columns_present = all(column in fields for column in primary_key)
        if primary_key and not key_columns_present:
            missing_key_columns = [column for column in primary_key if column not in fields]
        else:
            missing_key_columns = []
        if timestamp_column and timestamp_column not in fields:
            timestamp_error = f"timestamp column {timestamp_column!r} not found"
        else:
            timestamp_error = None

        for row in reader:
            row_count += 1
            for field in fields:
                value = row.get(field, "")
                counts[field] += 1
                if value is None or not value.strip():
                    missing[field] += 1
            if key_columns_present and primary_key:
                key = tuple((row.get(column) or "").strip() for column in primary_key)
                if key in keys:
                    duplicate_keys += 1
                keys.add(key)
            if timestamp_column and timestamp_column in fields:
                raw_time = row.get(timestamp_column, "")
                parsed = parse_time(raw_time)
                if parsed is not None:
                    times.append(parsed)
                elif not (raw_time or "").strip():
                    empty_timestamps += 1
                else:
                    invalid_timestamps += 1

    field_report = {
        field: {
            "non_empty": counts[field] - missing[field],
            "missing": missing[field],
            "missing_rate": round(missing[field] / row_count, 6) if row_count else 0.0,
        }
        for field in fields
    }
    return {
        "file": str(path),
        "rows": row_count,
        "columns": fields,
        "fields": field_report,
        "timestamp_column": timestamp_column,
        "empty_timestamps": empty_timestamps if timestamp_column and timestamp_column in fields else None,
        "unparseable_timestamps": invalid_timestamps if timestamp_column and timestamp_column in fields else None,
        "time_min": min(times).isoformat() if times else None,
        "time_max": max(times).isoformat() if times else None,
        "primary_key_columns": primary_key,
        "primary_key_missing_columns": missing_key_columns,
        "duplicate_primary_key_rows": duplicate_keys if key_columns_present else None,
        "errors": ([timestamp_error] if timestamp_error else [])
        + ([f"primary key columns not found: {missing_key_columns}"] if missing_key_columns else []),
    }


def check_foreign_key(local_path: Path, relation: str, where: str | None = None) -> dict:
    """Check local_column=parent_csv:parent_column without loading CSVs into memory."""
    if "=" not in relation or ":" not in relation.rsplit("=", 1)[-1]:
        raise ValueError("foreign key format must be local_column=parent_csv:parent_column")
    local_column, parent_spec = relation.split("=", 1)
    parent_name, parent_column = parent_spec.rsplit(":", 1)
    parent_path = Path(parent_name)
    if not parent_path.is_absolute():
        parent_path = local_path.parent / parent_path
    with parent_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if parent_column not in (reader.fieldnames or []):
            raise ValueError(f"parent column {parent_column!r} not found in {parent_path}")
        parent_values = {(row.get(parent_column) or "").strip() for row in reader}
    with local_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if local_column not in (reader.fieldnames or []):
            raise ValueError(f"local column {local_column!r} not found in {local_path}")
        where_column, where_value = (where.split("=", 1) if where and "=" in where else (None, None))
        if where and (where_column is None or where_column not in (reader.fieldnames or [])):
            raise ValueError("foreign-key condition must use an existing local column as column=value")
        total = 0
        missing = 0
        for row in reader:
            if where_column is not None and (row.get(where_column) or "").strip() != where_value:
                continue
            value = (row.get(local_column) or "").strip()
            if not value:
                continue
            total += 1
            if value not in parent_values:
                missing += 1
    return {
        "local_file": str(local_path),
        "local_column": local_column,
        "parent_file": str(parent_path),
        "parent_column": parent_column,
        "where": where,
        "checked_non_empty_values": total,
        "orphan_values": missing,
        "ok": missing == 0,
    }


def export_frame(args: argparse.Namespace) -> dict:
    if not all((args.timestamp_column, args.row_column, args.col_column, args.value_column, args.frame_time, args.frame_output)):
        raise ValueError("frame export requires timestamp, row, col, value, frame-time and frame-output options")
    frame_time = args.frame_time
    grid: list[list[float | None]] = [[None] * GRID_COLS for _ in range(GRID_ROWS)]
    seen_cell_ids = set()
    with Path(args.path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = (args.timestamp_column, args.row_column, args.col_column, args.value_column)
        missing = [field for field in required if field not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"frame columns not found: {missing}")
        for row in reader:
            if (row.get(args.timestamp_column) or "").strip() != frame_time:
                continue
            r, c = int(row[args.row_column]), int(row[args.col_column])
            key = cell_id(r, c)
            if key in seen_cell_ids:
                raise ValueError(f"duplicate cell at row={r}, col={c}")
            seen_cell_ids.add(key)
            value = float(row[args.value_column])
            if not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError(f"value at row={r}, col={c} must be finite and in [0,1]")
            if args.cell_id_column:
                supplied = int(row[args.cell_id_column])
                if supplied != key:
                    raise ValueError(f"cell_id mismatch at row={r}, col={c}: got {supplied}, expected {key}")
            grid[r][c] = value
    expected = GRID_ROWS * GRID_COLS
    if len(seen_cell_ids) != expected:
        raise ValueError(f"frame has {len(seen_cell_ids)} unique cells, expected {expected}")
    frame = make_frame(frame_time, args.product, grid, mock=False, model_version=None)
    output = Path(args.frame_output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(frame, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"frame_output": str(output), "shape": [GRID_ROWS, GRID_COLS], "cells": len(seen_cell_ids)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", help="CSV file or directory containing CSV files")
    parser.add_argument("--timestamp-column")
    parser.add_argument("--primary-key", default="", help="comma-separated columns forming a primary key")
    parser.add_argument(
        "--foreign-key",
        action="append",
        default=[],
        metavar="LOCAL=parent.csv:PARENT",
        help="repeatable; parent path is relative to the local CSV directory",
    )
    parser.add_argument("--foreign-key-where", help="apply condition column=value to all foreign-key checks")
    parser.add_argument("--row-column")
    parser.add_argument("--col-column")
    parser.add_argument("--cell-id-column")
    parser.add_argument("--value-column")
    parser.add_argument("--frame-time")
    parser.add_argument("--product", choices=("1h_24", "3h_8", "1h_3h"), default="1h_24")
    parser.add_argument("--frame-output")
    parser.add_argument("--report-output", help="optional JSON report path")
    args = parser.parse_args()
    source = Path(args.path)
    files = sorted(source.rglob("*.csv")) if source.is_dir() else [source]
    files = [file for file in files if file.is_file()]
    if not files:
        print(json.dumps({"ok": False, "errors": [f"no CSV files found under {source}"]}, ensure_ascii=False))
        return 1
    key_columns = [value.strip() for value in args.primary_key.split(",") if value.strip()]
    report = {"ok": True, "files": [profile_csv(file, args.timestamp_column, key_columns) for file in files]}
    report["ok"] = all(not item["errors"] for item in report["files"])
    if args.foreign_key:
        if source.is_dir():
            report["foreign_keys_error"] = "foreign-key checks require one local CSV input"
            report["ok"] = False
        else:
            try:
                report["foreign_keys"] = [
                    check_foreign_key(source, relation, args.foreign_key_where)
                    for relation in args.foreign_key
                ]
                report["ok"] = report["ok"] and all(item["ok"] for item in report["foreign_keys"])
            except (ValueError, OSError) as error:
                report["foreign_keys_error"] = str(error)
                report["ok"] = False
    if args.frame_output:
        if source.is_dir():
            print("--frame-output accepts one CSV file path as input", file=sys.stderr)
            return 2
        try:
            report["sample_frame"] = export_frame(args)
        except (ValueError, KeyError, OSError) as error:
            report["ok"] = False
            report["frame_error"] = str(error)
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.report_output:
        Path(args.report_output).write_text(rendered + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

