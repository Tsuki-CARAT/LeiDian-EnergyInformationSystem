"""Generate one complete validation day locally, leaving the two-origin #11 index intact."""

from importlib import import_module
from pathlib import Path


def run():
    export = import_module("04_line_risk")
    path = Path(__file__).resolve().parents[2] / "results/forecast_history/2026-06-23"
    previous = export.OUT
    try:
        export.OUT = path
        export.run(first=22 * 96, size=96)
    finally:
        export.OUT = previous


if __name__ == "__main__":
    try:
        run()
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        raise SystemExit(f"全日预测导出失败，请检查本地冻结输入。{exc}") from exc
