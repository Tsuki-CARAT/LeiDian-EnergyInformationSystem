#!/usr/bin/env python3
"""Audit the supplied CSV package without copying its records into Git."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_csv import check_foreign_key, profile_csv  # noqa: E402

EXPECTED_ROWS = {
    "faults.csv": 23,
    "grid_2km.csv": 4615,
    "lightning_points_202606.csv": 378741,
    "lines.csv": 10,
    "measures_library.csv": 18,
    "regulations_index.csv": 8,
    "towers.csv": 2272,
    "weather_1h_2km.csv": 1416960,
}
TABLES = {
    "faults.csv": ("fault_time", ["fault_id"]),
    "grid_2km.csv": (None, ["cell_id"]),
    "lightning_points_202606.csv": ("time", []),
    "lines.csv": (None, ["line_id"]),
    "measures_library.csv": (None, ["measure_id"]),
    "regulations_index.csv": (None, ["reg_id"]),
    "towers.csv": (None, ["tower_id"]),
    "weather_1h_2km.csv": ("time", ["time", "cell_id"]),
}
RELATIONS = [
    ("faults.csv", "line_id=lines.csv:line_id", None),
    ("towers.csv", "line_id=lines.csv:line_id", None),
    ("towers.csv", "cell_id=grid_2km.csv:cell_id", None),
    ("lightning_points_202606.csv", "cell_id=grid_2km.csv:cell_id", "in_grid=1"),
    ("weather_1h_2km.csv", "cell_id=grid_2km.csv:cell_id", None),
]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_cell_ids(data_dir: Path, name: str, row_col: str, col_col: str, id_col: str, in_grid_only: bool = False) -> dict:
    rows = skipped = empty = mismatches = 0
    row_min, row_max, col_min, col_max = 65, -1, 71, -1
    with (data_dir / name).open("r", encoding="utf-8-sig", newline="") as stream:
        for record in csv.DictReader(stream):
            rows += 1
            if in_grid_only and record.get("in_grid") != "1":
                skipped += 1
                continue
            values = [record.get(column, "") for column in (row_col, col_col, id_col)]
            if not all((value or "").strip() for value in values):
                empty += 1
                continue
            row, col, supplied = map(int, values)
            row_min, row_max = min(row_min, row), max(row_max, row)
            col_min, col_max = min(col_min, col), max(col_max, col)
            if supplied != row * 71 + col or not (0 <= row < 65 and 0 <= col < 71):
                mismatches += 1
    return {
        "rows": rows,
        "out_of_grid_skipped": skipped,
        "empty_triplets": empty,
        "formula_or_bounds_mismatches": mismatches,
        "row_range": [row_min if row_max >= 0 else None, row_max if row_max >= 0 else None],
        "col_range": [col_min if col_max >= 0 else None, col_max if col_max >= 0 else None],
        "ok": empty == 0 and mismatches == 0,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, help="local directory containing the eight source CSV files")
    parser.add_argument("--output", help="optional aggregate JSON path, preferably outside the repository")
    args = parser.parse_args()
    data_dir = Path(args.data_dir)
    report = {"data_dir": str(data_dir), "tables": {}, "foreign_keys": [], "cell_id_checks": {}}
    for name, (timestamp_column, primary_key) in TABLES.items():
        path = data_dir / name
        if not path.is_file():
            report["tables"][name] = {"errors": [f"file missing: {path}"]}
            continue
        profile = profile_csv(path, timestamp_column, primary_key)
        report["tables"][name] = {
            "rows": profile["rows"],
            "sha256": file_sha256(path),
            "expected_rows_from_dictionary": EXPECTED_ROWS[name],
            "row_count_matches_dictionary": profile["rows"] == EXPECTED_ROWS[name],
            "columns": profile["columns"],
            "fields": profile["fields"],
            "time_min": profile["time_min"],
            "time_max": profile["time_max"],
            "empty_timestamps": profile["empty_timestamps"],
            "unparseable_timestamps": profile["unparseable_timestamps"],
            "primary_key_columns": primary_key,
            "duplicate_primary_key_rows": profile["duplicate_primary_key_rows"],
            "errors": profile["errors"],
        }
    for local_name, relation, where in RELATIONS:
        try:
            report["foreign_keys"].append(check_foreign_key(data_dir / local_name, relation, where))
        except (OSError, ValueError) as error:
            report["foreign_keys"].append({"local_file": local_name, "relation": relation, "ok": False, "error": str(error)})
    for args_tuple in [
        ("grid_2km.csv", "row", "col", "cell_id", False),
        ("lightning_points_202606.csv", "row", "col", "cell_id", True),
        ("weather_1h_2km.csv", "row", "col", "cell_id", False),
        ("towers.csv", "grid_row", "grid_col", "cell_id", False),
    ]:
        name, row_col, col_col, id_col, in_grid_only = args_tuple
        report["cell_id_checks"][name] = check_cell_ids(data_dir, name, row_col, col_col, id_col, in_grid_only)
    with (data_dir / "lightning_points_202606.csv").open("r", encoding="utf-8-sig", newline="") as stream:
        in_grid_rows = sum(record.get("in_grid") == "1" for record in csv.DictReader(stream))
    report["lightning_in_grid_rows"] = in_grid_rows
    report["lightning_in_grid_matches_dictionary"] = in_grid_rows == 372914
    report["ok"] = (
        all(
            table.get("row_count_matches_dictionary")
            and not table.get("errors")
            and not table.get("duplicate_primary_key_rows")
            and table.get("empty_timestamps") in (None, 0)
            and table.get("unparseable_timestamps") in (None, 0)
            for table in report["tables"].values()
        )
        and all(relation.get("ok") for relation in report["foreign_keys"])
        and all(item["ok"] for item in report["cell_id_checks"].values())
        and report["lightning_in_grid_matches_dictionary"]
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.output:
        destination = Path(args.output)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(rendered + "\n", encoding="utf-8")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
