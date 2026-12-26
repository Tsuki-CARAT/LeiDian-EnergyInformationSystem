"""Stable, dependency-free contracts for lightning probability frames."""

from __future__ import annotations

from datetime import datetime
import math
from typing import Any, Iterable, Sequence

GRID_ROWS = 65
GRID_COLS = 71
GRID_RESOLUTION_KM = 2
FRAME_MINUTES = 15
PRODUCTS = ("1h_24", "3h_8", "1h_3h")


def cell_id(row: int, col: int) -> int:
    if not 0 <= row < GRID_ROWS or not 0 <= col < GRID_COLS:
        raise ValueError(f"grid coordinate outside 65x71: row={row}, col={col}")
    return row * GRID_COLS + col


def validate_frame_time(value: str) -> str:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("frame_time must include a UTC marker or explicit timezone offset")
    if parsed.minute % FRAME_MINUTES or parsed.second or parsed.microsecond:
        raise ValueError("frame_time must align to a 15-minute boundary")
    return parsed.isoformat().replace("+00:00", "Z")


def validate_probability_grid(grid: Sequence[Sequence[float]]) -> None:
    if len(grid) != GRID_ROWS:
        raise ValueError(f"probability_grid must have {GRID_ROWS} rows")
    for row_index, row in enumerate(grid):
        if len(row) != GRID_COLS:
            raise ValueError(
                f"probability_grid row {row_index} must have {GRID_COLS} columns"
            )
        for col_index, value in enumerate(row):
            number = float(value)
            if not math.isfinite(number) or not 0 <= number <= 1:
                raise ValueError(
                    f"probability at ({row_index}, {col_index}) must be finite and in [0, 1]"
                )


def make_frame(
    frame_time: str,
    product: str,
    probability_grid: Sequence[Sequence[float]],
    *,
    lightning_points: Iterable[dict[str, Any]] = (),
    line_risks: Iterable[dict[str, Any]] = (),
    mock: bool = False,
    model_version: str | None = None,
) -> dict[str, Any]:
    if product not in PRODUCTS:
        raise ValueError(f"unsupported product {product!r}; expected one of {PRODUCTS}")
    normalized_time = validate_frame_time(frame_time)
    validate_probability_grid(probability_grid)
    return {
        "schema_version": "1.0.0",
        "frame_time": normalized_time,
        "product": product,
        "grid": {
            "rows": GRID_ROWS,
            "cols": GRID_COLS,
            "resolution_km": GRID_RESOLUTION_KM,
            "cell_id_formula": "row * 71 + col",
            "coordinate_origin": "bottom_left_zero_based",
        },
        "probability_grid": [list(map(float, row)) for row in probability_grid],
        "lightning_points": list(lightning_points),
        "line_risks": list(line_risks),
        "is_mock": mock,
        "model_version": model_version,
    }

