"""Independent observations and verification, kept separate from model inputs."""
from datetime import datetime, timedelta, timezone

import numpy as np
from line_risk import records

ZONE = timezone(timedelta(hours=8))
BEGIN = datetime(2026, 6, 1, tzinfo=ZONE)
STEP = timedelta(minutes=15)
BINS = {"probability": [.20, .35, .50], "conditional_count": [2, 5, 10],
        "conditional_peak_ka": [10, 30, 60]}


def stamp(i):
    return (BEGIN + i * STEP).isoformat()


def window(product, head):
    if product == "1h_3h" and head in (1, 2):
        return 0, 4 if head == 1 else 12
    width = {"1h_24": 4, "3h_8": 12}.get(product)
    if not width or not 1 <= head <= 96 // width:
        raise ValueError("产品或头号无效")
    return width * (head - 1), width * head


def grades(field, name):
    if field is None:
        raise ValueError("缺少预测，无法分级")
    x = np.asarray(field)
    if (not np.all(np.isfinite(x)) or np.any(x < 0)
            or (name == "probability" and np.any(x > 1))):
        raise ValueError("预测数值无效")
    return np.searchsorted(BINS[name], x, side="right") + 1


def observations(path, start, stop):
    """Rebuild only the selected evaluation segment, independently from raw points."""
    counts = np.zeros((stop - start, 4615), np.int32)
    peaks = np.zeros_like(counts, dtype=np.float32)
    points = [[] for _ in counts]
    for row in records(path):
        if row["in_grid"] != "1":
            continue
        at = datetime.fromisoformat(row["time"]).replace(tzinfo=ZONE)
        pos = (at - BEGIN) // STEP - start
        if not 0 <= pos < len(counts):
            continue
        r, c, cell = (int(row[k]) for k in ("row", "col", "cell_id"))
        ka = float(row["current_ka"])
        if not (0 <= r < 65 and 0 <= c < 71 and cell == 71 * r + c and np.isfinite(ka)):
            raise ValueError("实况格点或电流无效")
        counts[pos, cell] += 1
        peaks[pos, cell] = max(peaks[pos, cell], abs(ka))
        points[pos].append(dict(event_time=at.isoformat(), row=r, col=c, cell_id=cell,
                                current_ka=ka))
    return counts, peaks, points


def targets(counts, peaks, origins, offsets):
    lo, hi = offsets
    if not (0 <= lo < hi and origins > 0 and origins - 1 + hi <= len(counts)
            and counts.shape == peaks.shape):
        raise ValueError("实况未覆盖完整预测窗口")
    n = np.zeros_like(counts[:origins])
    peak = np.zeros_like(peaks[:origins])
    for k in range(lo, hi):
        n += counts[k:k + origins]
        np.maximum(peak, peaks[k:k + origins], out=peak)
    return n, peak


def score(p, truth, threshold):
    if p.shape != truth.shape or truth.dtype != bool or not 0 < threshold < 1:
        raise ValueError("校验标签、形状或阈值无效")
    if not np.all((0 <= p) & (p <= 1)):
        raise ValueError("校验概率无效")
    tn, fp, fn, tp = np.bincount(
        (2 * truth + (p >= np.float32(threshold))).ravel(), minlength=4).tolist()
    return dict(tp=tp, fp=fp, fn=fn, tn=tn, POD=tp / (tp + fn) if tp + fn else None,
                FAR=fp / (tp + fp) if tp + fp else None,
                CSI=tp / (tp + fp + fn) if tp + fp + fn else None)


def conditional_errors(pred, truth, mask, name):
    if pred.shape != truth.shape or mask.shape != pred.shape:
        raise ValueError("条件预测与标签维度不符")
    x, y = pred[mask].astype(float), truth[mask].astype(float)
    return dict(n=len(x), abs_error=float(np.abs(x - y).sum()),
                same_grade=int((grades(x, name) == grades(y, name)).sum()))
