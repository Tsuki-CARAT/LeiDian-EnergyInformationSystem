"""Compare alarms on the same labels, without moving a cut on the later block."""
import numpy as np
from precision_metrics import scan, points, mean_all, RATES
from verify_storm import direct, transfer
from issue10_calibration import rank_stats


def equal_hits(p, y, k):
    """Diagnostic only. Never split a tie using labels."""
    positives = p[y]
    if not 0 < k <= positives.size:
        return None
    threshold = float(np.partition(positives, -k)[-k])
    point = direct(p, y, threshold)
    return point if point["tp"] == k else None


def evaluate(p, y, reference=None):
    if p.shape != y.shape or y.dtype != bool or p.dtype != np.float32 or p.shape != (334,4615):
        raise ValueError("验证域或类型不一致")
    table, stats = scan(y, p)
    best = points(table)[0]
    if best != direct(p, y, best["threshold"]):
        raise ValueError("最大 CSI 决策不一致")
    k = best["tp"] if reference is None else reference["best"]["tp"]
    strict = best if reference is None else points(table, k)[1]
    exact = equal_hits(p, y, k)
    if strict and (strict["tp"] < k or strict != direct(p, y, strict["threshold"])):
        raise ValueError("检出下限检查失败")
    return dict(best=best, strict=strict, exact=exact, transfer=transfer(p,y),
                ap=rank_stats(p,y,table), brier=stats["brier"], ece=stats["ece"],
                floor_tp=k, exact_available=exact is not None,
                scan=[[r["tp"],r["fp"]] for r in table])


def summary(heads):
    rows = {k:mean_all([h[k] for h in heads]) for k in ("ap","brier","ece")}
    for mode in ("best", "strict", "exact", "transfer"):
        rows[mode+"_available"] = sum(h[mode] is not None for h in heads)
        for k in RATES:
            rows[mode+"_"+k] = mean_all([h[mode][k] if h[mode] else None for h in heads])
    return rows
