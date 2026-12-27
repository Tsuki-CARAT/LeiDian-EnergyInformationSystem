"""Task-book §5.2. Every tower contributes once, even when several share a cell."""
import csv
import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Line:
    name: str
    voltage: float
    faults: int
    cells: tuple[int, ...]

    @property
    def history(self):
        return 1 + min(self.faults, 5) * 0.04


def records(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def inventory(root):
    ledger = {}
    for row in records(root / "lines.csv"):
        name = row["line_id"]
        voltage = float(row["voltage_kv"])
        count, faults = int(row["tower_count"]), int(row["historical_fault_count"])
        if (not name or name in ledger or count < 1 or faults < 0 or
                not math.isfinite(voltage) or voltage <= 0):
            raise ValueError("线路台账重复或参数无效")
        ledger[name] = (voltage, faults, count, [])
    ids = set()
    for row in records(root / "towers.csv"):
        key, name = row["tower_id"], row["line_id"]
        r, c, cell = (int(row[k]) for k in ("grid_row", "grid_col", "cell_id"))
        if (not key or key in ids or name not in ledger or row["in_grid"] != "1"
                or not (0 <= r < 65 and 0 <= c < 71 and cell == r * 71 + c)):
            raise ValueError("杆塔重复、归属错误或格点编号无效")
        ids.add(key)
        ledger[name][3].append(cell)
    if not ledger or any(n != len(cells) for _, _, n, cells in ledger.values()):
        raise ValueError("杆塔总数与台账不一致")
    return [Line(k, v, h, tuple(cells)) for k, (v, h, _, cells) in ledger.items()]


def level(score):
    return "红" if score >= .50 else "橙" if score >= .35 else "黄" if score >= .20 else "蓝"


def rank(grid, lines):
    p = np.asarray(grid, dtype=float)
    if p.shape != (65, 71) or not np.all((p >= 0) & (p <= 1)):
        raise ValueError("线路计算需要完整、有限的 65×71 原始概率")
    raw = p.ravel().tolist()
    rows = []
    for line in lines:
        values = [raw[cell] for cell in line.cells]
        mean = math.fsum(values) / len(values)
        score = mean * (line.voltage / 10) * line.history
        rows.append(dict(line_id=line.name, tower_count=len(values), tower_prob_mean=mean,
                         exposed_towers=sum(v >= .35 for v in values),
                         risk_score=score, risk_level=level(score)))
    return sorted(rows, key=lambda r: (-r["risk_score"], r["line_id"]))


SCENARIOS = ("全塔均值", "最高 10 基均值", "暴露 ≥ 0.20", "暴露 ≥ 0.50",
             "关闭历史系数", "严重度 × 0.8", "严重度 × 1.2")


def sensitivity(fields, lines):
    """Sum red/orange line occurrences and exposed towers across origins for one head."""
    p = np.asarray(fields, dtype=np.float64).reshape(len(fields), 4615)
    if not len(p) or not np.all((p >= 0) & (p <= 1)):
        raise ValueError("敏感性分析输入概率无效")
    result = np.zeros((len(SCENARIOS), 3), dtype=np.int64)
    maxima = np.zeros(len(SCENARIOS))
    highest = 0.
    for line in lines:
        v = p[:, line.cells]
        highest = max(highest, float(v.max()))
        k = min(10, v.shape[1])
        top = np.partition(v, -k, axis=1)[:, -k:].mean(1)
        voltage = line.voltage / 10
        raw = v.mean(1) * voltage
        score = raw * line.history
        n = np.count_nonzero(v >= .35)
        exposures = [n, n, np.count_nonzero(v >= .2), np.count_nonzero(v >= .5), n, n, n]
        scores = [score, top * voltage * line.history, score, score, raw, score * .8, score * 1.2]
        maxima = np.maximum(maxima, [s.max() for s in scores])
        for row, s, count in zip(result, scores, exposures, strict=True):
            red = np.count_nonzero(s >= .5)
            row += (red, np.count_nonzero(s >= .35) - red, count)
    return result, maxima, highest
