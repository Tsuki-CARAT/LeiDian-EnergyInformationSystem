"""Reconcile the bounded Flink Kafka output with the local June 15 Parquet batch."""

from __future__ import annotations

import argparse
import json
import math
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb

ROOT = Path(__file__).resolve().parents[2]
PARQUET = ROOT / "model_training/local_outputs/issue6/lightning/date=2026-06-15/points.parquet"
TOPIC = "lightning-windows"
RUN_ID = "step4-june15-20261229"
DATA_VERSION = "csv-v2-202606"
SOURCE_SHA256 = "f30fc2737ed2c76e0e7600b1fc3cd17d0b34528b9a92abdbcbeab63b9f36cee6"


def expected_rows() -> dict[tuple[str, int], tuple[int, float]]:
    query = """
        SELECT strftime(time_bucket(INTERVAL '15 minutes', time), '%Y-%m-%d %H:%M:%S') AS window_start,
               cell_id, COUNT(*) AS event_count, MAX(ABS(current_ka)) AS max_abs_current_ka
        FROM read_parquet(?)
        WHERE in_grid = 1
        GROUP BY 1, 2
        ORDER BY 1, 2
    """
    with duckdb.connect() as db:
        rows = db.execute(query, [str(PARQUET)]).fetchall()
        nonempty_windows = db.execute(
            "SELECT COUNT(DISTINCT time_bucket(INTERVAL '15 minutes', time)) FROM read_parquet(?) WHERE in_grid=1",
            [str(PARQUET)],
        ).fetchone()[0]
        nonempty_minutes = db.execute(
            "SELECT COUNT(DISTINCT date_trunc('minute', time)) FROM read_parquet(?) WHERE in_grid=1",
            [str(PARQUET)],
        ).fetchone()[0]
    return {(start, int(cell_id)): (int(count), float(peak)) for start, cell_id, count, peak in rows}, int(nonempty_windows), int(nonempty_minutes)


def read_flink_rows(container: str, expected_count: int) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    command = [
        "docker", "exec", container,
        "/opt/kafka/bin/kafka-console-consumer.sh",
        "--bootstrap-server", "localhost:9092",
        "--topic", TOPIC,
        "--from-beginning",
        "--max-messages", str(expected_count),
        "--property", "print.key=true",
        "--property", "key.separator=|",
    ]
    result = subprocess.run(command, check=True, capture_output=True, text=True, encoding="utf-8", timeout=120)
    parsed = []
    for line in result.stdout.splitlines():
        if "|" not in line:
            continue
        key, value = line.split("|", 1)
        parsed.append((json.loads(key), json.loads(value)))
    if len(parsed) != expected_count:
        raise AssertionError(f"Kafka output count {len(parsed)} != expected {expected_count}")
    return parsed


def verify(container: str = "lightning-kafka") -> dict[str, Any]:
    expected, nonempty_windows, nonempty_minutes = expected_rows()
    actual_rows = read_flink_rows(container, len(expected))
    actual: dict[tuple[str, int], tuple[int, float]] = {}
    run_ids = set()
    versions = set()
    source_hashes = set()
    end_mismatches = 0
    incomplete_flags = 0
    for key, value in actual_rows:
        run_id = key["run_id"]
        window_start = key["window_start"]
        cell_id = int(key["cell_id"])
        run_ids.add(run_id)
        versions.add(key["data_version"])
        source_hashes.add(value["source_sha256"])
        start = datetime.strptime(window_start, "%Y-%m-%d %H:%M:%S")
        if value.get("window_end") != (start + timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S"):
            end_mismatches += 1
        incomplete_flags += int(value.get("window_complete") is not False)
        identity = (window_start, cell_id)
        if identity in actual:
            raise AssertionError(f"duplicate output key: {identity}")
        actual[identity] = (int(value["event_count"]), float(value["max_abs_current_ka"]))

    missing = set(expected) - set(actual)
    extra = set(actual) - set(expected)
    count_mismatches = peak_mismatches = 0
    max_peak_abs_error = 0.0
    for identity in set(expected) & set(actual):
        expected_count, expected_peak = expected[identity]
        actual_count, actual_peak = actual[identity]
        count_mismatches += int(expected_count != actual_count)
        peak_error = abs(expected_peak - actual_peak)
        max_peak_abs_error = max(max_peak_abs_error, peak_error)
        peak_mismatches += int(not math.isclose(expected_peak, actual_peak, rel_tol=0.0, abs_tol=1e-9))

    summary = {
        "source": "02_原始数据/lightning_points_202606.csv via existing June 15 Parquet",
        "parquet_path": PARQUET.relative_to(ROOT).as_posix(),
        "topic": TOPIC,
        "run_id": sorted(run_ids),
        "data_version": sorted(versions),
        "source_sha256": sorted(source_hashes),
        "expected_in_grid_events": sum(count for count, _ in expected.values()),
        "expected_nonempty_minutes": nonempty_minutes,
        "expected_nonempty_15m_windows": nonempty_windows,
        "expected_window_cell_keys": len(expected),
        "flink_window_cell_records": len(actual),
        "missing_keys": len(missing),
        "extra_keys": len(extra),
        "count_mismatches": count_mismatches,
        "peak_mismatches": peak_mismatches,
        "max_peak_abs_error_ka": max_peak_abs_error,
        "window_end_mismatches": end_mismatches,
        "window_complete_true_or_missing": incomplete_flags,
        "all_checks_passed": not (missing or extra or count_mismatches or peak_mismatches or end_mismatches or incomplete_flags)
        and run_ids == {RUN_ID}
        and versions == {DATA_VERSION}
        and source_hashes == {SOURCE_SHA256},
    }
    if not summary["all_checks_passed"]:
        raise AssertionError(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--container", default="lightning-kafka")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = verify(args.container)
    rendered = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
