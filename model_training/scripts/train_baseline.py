#!/usr/bin/env python3
"""Train three small logistic-regression baselines with chronological splits."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lei_dian_contract import validate_frame_time  # noqa: E402

PRODUCT_LABELS = {
    "1h_24": "label_1h_24",
    "3h_8": "label_3h_8",
    "1h_3h": "label_1h_3h",
}


def parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-min(value, 700))
        return 1.0 / (1.0 + z)
    z = math.exp(max(value, -700))
    return z / (1.0 + z)


def fit_logistic(x: list[list[float]], y: list[int], seed: int, epochs: int = 300, lr: float = 0.1) -> list[float]:
    rng = random.Random(seed)
    weights = [rng.uniform(-0.01, 0.01) for _ in range(len(x[0]) + 1)]
    n = len(x)
    for _ in range(epochs):
        gradient = [0.0] * len(weights)
        for features, target in zip(x, y):
            probability = sigmoid(weights[0] + sum(w * value for w, value in zip(weights[1:], features)))
            error = probability - target
            gradient[0] += error
            for index, value in enumerate(features, 1):
                gradient[index] += error * value
        weights = [weight - lr * grad / n for weight, grad in zip(weights, gradient)]
    return weights


def metrics(weights: list[float], x: list[list[float]], y: list[int]) -> dict:
    if not y:
        return {"samples": 0}
    probabilities = [sigmoid(weights[0] + sum(w * v for w, v in zip(weights[1:], row))) for row in x]
    eps = 1e-15
    brier = sum((p - label) ** 2 for p, label in zip(probabilities, y)) / len(y)
    log_loss = -sum(label * math.log(max(p, eps)) + (1 - label) * math.log(max(1 - p, eps)) for p, label in zip(probabilities, y)) / len(y)
    predicted = [int(p >= 0.5) for p in probabilities]
    accuracy = sum(a == b for a, b in zip(predicted, y)) / len(y)
    positives = sum(y)
    return {
        "samples": len(y),
        "positive_rate": positives / len(y),
        "accuracy_at_0_5": accuracy,
        "brier_score": brier,
        "log_loss": log_loss,
    }


def fit_scaler(x: list[list[float]]) -> tuple[list[float], list[float]]:
    means = [sum(row[i] for row in x) / len(x) for i in range(len(x[0]))]
    scales = []
    for i, mean in enumerate(means):
        variance = sum((row[i] - mean) ** 2 for row in x) / len(x)
        scales.append(math.sqrt(variance) or 1.0)
    return means, scales


def transform(x: list[list[float]], means: list[float], scales: list[float]) -> list[list[float]]:
    return [[(value - mean) / scale for value, mean, scale in zip(row, means, scales)] for row in x]


def chronological_split(rows: list[dict], timestamp_column: str, train_ratio: float = 0.70, validation_ratio: float = 0.15) -> dict[str, list[dict]]:
    ordered = sorted(rows, key=lambda row: parse_time(row[timestamp_column]))
    unique_times = sorted({parse_time(row[timestamp_column]) for row in ordered})
    if len(unique_times) < 3:
        raise ValueError("at least three distinct timestamps are required")
    time_count = len(unique_times)
    train_end = min(max(1, int(time_count * train_ratio)), time_count - 2)
    validation_end = max(train_end + 1, int(time_count * (train_ratio + validation_ratio)))
    validation_end = min(validation_end, time_count - 1)
    train_times = set(unique_times[:train_end])
    validation_times = set(unique_times[train_end:validation_end])
    test_times = set(unique_times[validation_end:])
    return {
        "train": [row for row in ordered if parse_time(row[timestamp_column]) in train_times],
        "validation": [row for row in ordered if parse_time(row[timestamp_column]) in validation_times],
        "test": [row for row in ordered if parse_time(row[timestamp_column]) in test_times],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", required=True, help="local sample-level CSV, never copied into this repository")
    parser.add_argument("--features", required=True, help="comma-separated numeric feature columns")
    parser.add_argument("--timestamp-column", default="frame_time")
    parser.add_argument("--output-dir", required=True, help="write artifacts to a local directory")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--train-ratio", type=float, default=0.70)
    parser.add_argument("--validation-ratio", type=float, default=0.15)
    args = parser.parse_args()
    if not 0 < args.train_ratio < 1 or not 0 < args.validation_ratio < 1 or args.train_ratio + args.validation_ratio >= 1:
        parser.error("train and validation ratios must be positive and leave a non-empty test split")
    source = Path(args.csv)
    feature_names = [name.strip() for name in args.features.split(",") if name.strip()]
    if not feature_names:
        parser.error("at least one feature column is required")
    with source.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = [args.timestamp_column, *feature_names, *PRODUCT_LABELS.values()]
        missing = [name for name in required if name not in (reader.fieldnames or [])]
        if missing:
            parser.error(f"required columns missing from CSV: {missing}")
        rows = list(reader)
    if len(rows) < 3:
        parser.error("at least three chronological samples are required")
    try:
        for row in rows:
            validate_frame_time(row[args.timestamp_column])
        rows.sort(key=lambda row: parse_time(row[args.timestamp_column]))
        times = [parse_time(row[args.timestamp_column]) for row in rows]
    except (ValueError, TypeError) as error:
        parser.error(f"timestamps must be valid ISO-8601 values: {error}")
    try:
        splits = chronological_split(rows, args.timestamp_column, args.train_ratio, args.validation_ratio)
    except ValueError as error:
        parser.error(str(error))
    if not splits["train"] or not splits["validation"] or not splits["test"]:
        parser.error("not enough rows for non-empty train, validation and test splits")
    artifact = {
        "dataset_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "seed": args.seed,
        "feature_columns": feature_names,
        "timestamp_column": args.timestamp_column,
        "split_strategy": "chronological_no_shuffle",
        "split_ratios_requested": {"train": args.train_ratio, "validation": args.validation_ratio, "test": 1 - args.train_ratio - args.validation_ratio},
        "split_boundaries": {
            name: {"samples": len(part), "first_time": part[0][args.timestamp_column], "last_time": part[-1][args.timestamp_column]}
            for name, part in splits.items()
        },
        "known_limitations": [
            "baseline only; no hyperparameter selection, calibration or production model claim",
            "label windows and feature availability must be verified against the course task book and data dictionary",
            "standardization is fitted on train only; missing and non-finite feature values are rejected",
            "label window semantics and event-to-grid mapping must be verified against course materials",
        ],
        "products": {},
    }
    for index, (product, label_name) in enumerate(PRODUCT_LABELS.items()):
        y_by_split = {}
        x_by_split = {}
        for split_name, part in splits.items():
            try:
                x_by_split[split_name] = [[float(row[name]) for name in feature_names] for row in part]
                if any(not math.isfinite(value) for sample in x_by_split[split_name] for value in sample):
                    raise ValueError("features must be finite numbers")
                labels = [int(row[label_name]) for row in part]
            except (ValueError, TypeError) as error:
                parser.error(f"invalid numeric feature or label for {product}: {error}")
            if any(label not in (0, 1) for label in labels):
                parser.error(f"{label_name} must contain only 0 or 1")
            y_by_split[split_name] = labels
        means, scales = fit_scaler(x_by_split["train"])
        x_by_split = {
            split_name: transform(values, means, scales)
            for split_name, values in x_by_split.items()
        }
        weights = fit_logistic(x_by_split["train"], y_by_split["train"], args.seed + index)
        artifact["products"][product] = {
            "label_column": label_name,
            "feature_scaler": {"mean": means, "scale": scales},
            "weights": weights,
            "metrics": {split_name: metrics(weights, x_by_split[split_name], y_by_split[split_name]) for split_name in splits},
        }
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    destination = out / "training_manifest.json"
    destination.write_text(json.dumps(artifact, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"ok": True, "manifest": str(destination), "samples": n, "split": {name: len(part) for name, part in splits.items()}}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

