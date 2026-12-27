"""Fit on validation only. Serializable calibrators and fixed-cut replay."""
import numpy as np
from sklearn.isotonic import IsotonicRegression

from precision_metrics import CUTS, points, scan, mean_all
from validation_calibration import fit, calibrate, quality, FIRST, LATER
from verify_storm import direct
from train_precision import VAL, base

METHODS = ("raw", "temperature", "platt", "isotonic")
SCALARS = ("prevalence", "brier", "ece", "ap", "bss", "rate_brier")
DECISIONS = ("CSI", "POD", "FAR", "precision", "HSS", "tp", "fp", "fn", "tn", "alerts")


def check(p, y):
    if (p.shape != y.shape or not p.size or y.dtype != np.bool_
            or not np.all((p >= 0) & (p <= 1))):
        raise ValueError("验证输入越界或未对齐")


def fit_all(p, y, device="cpu"):
    check(p, y)
    pars = fit(p, y, 1., device)
    del pars["inverse"]
    iso = IsotonicRegression(out_of_bounds="clip").fit(p.ravel().astype(float), y.ravel())
    pars["isotonic"] = dict(x=iso.X_thresholds_.tolist(), y=iso.y_thresholds_.tolist())
    return pars


def apply(p, method, params):
    if method not in METHODS or not np.all((p >= 0) & (p <= 1)):
        raise ValueError("未知校准方法或概率越界")
    if method == "isotonic":
        x, y = (np.asarray(params[k], float) for k in ("x", "y"))
        if (not x.size or x.shape != y.shape or not np.all((0 <= x) & (x <= 1))
                or not np.all((0 <= y) & (y <= 1)) or np.any(np.diff(x) <= 0)
                or np.any(np.diff(y) < 0)):
            raise ValueError("保序节点无效")
        return np.interp(p, x, y).astype(np.float32)
    a, b = params
    if (not np.isfinite([a, b]).all() or a <= 0 or (method != "platt" and b != 0)
            or (method == "raw" and a != 1)):
        raise ValueError("校准系数无效")
    return calibrate(p, params).astype(np.float32, copy=False)


def rank_stats(p, y, table=None):
    # Compute AP at unique positive scores, including all tied negatives.
    pos, neg = np.sort(p[y]), np.sort(p[~y])
    if table is not None:
        counts = [len(a) - np.searchsorted(a, CUTS) for a in (pos, neg)]
        if not np.array_equal(np.column_stack(counts), [[r["tp"], r["fp"]] for r in table]):
            raise ValueError("独立排序与分箱扫描不一致")
    if not len(pos):
        return None
    scores, n = np.unique(pos, return_counts=True)
    tp = n[::-1].cumsum()[::-1]
    fp = len(neg) - np.searchsorted(neg, scores)
    return float(np.dot(n / len(pos), tp / (tp + fp)))


def frame_check(p):
    for i, frame in enumerate(p):
        lo, hi = float(frame.min()), float(frame.max())
        if hi > lo:
            return dict(origin=VAL[0]+i, low=lo, high=hi,
                        alerts=[int((frame >= t).sum()) for t in (lo, hi)])
    return dict(reason="所有帧内部均为常数，无法跨越同帧不同分数")


def summarize(rows):
    result = {k: mean_all([r[k] for r in rows]) for k in SCALARS}
    result.update({k: mean_all([r["point"][k] for r in rows]) for k in DECISIONS})
    return result


def best_probability(summary):
    return min(METHODS, key=lambda m: (summary[m]["brier"], summary[m]["ece"]))


def blocks(p, y, cut):
    return [dict(start=VAL[0]+i, stop=VAL[0]+i+30,
                 **direct(p[i:i+30], y[i:i+30], cut)) for i in range(0, FIRST, 30)]


def score(p, y, rate, transfer, short, device):
    # For transfer, neither the calibrator nor the threshold sees the late block.
    stop = FIRST if transfer else len(y)
    params = fit_all(p[:stop], y[:stop], device)
    results = {}
    for method, coef in params.items():
        q = apply(p, method, coef)
        table, stats = scan(y[:stop], q[:stop])
        pick = points(table)[0]
        cut = pick["threshold"]
        base.require(direct(q[:stop], y[:stop], cut) == pick, "最大 CSI 复验失败")
        ap = rank_stats(q[:stop], y[:stop], table)
        point = pick
        if transfer:
            late, truth = q[LATER:], y[LATER:]
            stats = quality(late, truth)
            point = direct(late, truth, cut)
            ap = rank_stats(late, truth)
        prevalence = stats["prevalence"]
        br = prevalence*(1-rate)**2 + (1-prevalence)*rate**2
        row = dict(stats, params=coef, point=point, ap=ap, rate_brier=br,
                   bss=1-stats["brier"]/br if br else None,
                   scan=table, fit_best=pick)
        if not transfer:
            row["reverse"] = frame_check(q)
        if short:
            row["first_four_blocks"] = blocks(q, y, cut)
        results[method] = row
    return results


def assess(p, y, rate, short, device):
    check(p, y)
    if p.shape != (VAL[1]-VAL[0], 65*71) or not 0 <= rate <= 1:
        raise ValueError("须使用完整验证段及训练基率")
    return {name: score(p, y, rate, name == "transfer", short, device)
            for name in ("transfer", "full")}
