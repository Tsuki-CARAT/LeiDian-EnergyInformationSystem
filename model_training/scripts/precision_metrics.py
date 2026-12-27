"""Issue 25: decisions on validation only. Undefined rates remain null."""
import numpy as np

CUTS = np.arange(1, 100, dtype=np.float32) / 100
RATES = ("CSI", "POD", "precision", "FAR", "HSS", "threshold", "tp", "fp", "fn", "tn", "alerts")
QUAL = ("brier", "ece", "bss")
SEEDS = (2026, 2027)


def ratio(n, d):
    return n/d if d else None


def metrics(tp, fp, fn, tn, cut):
    alerts = tp+fp
    return dict(threshold=cut, tp=tp, fp=fp, fn=fn, tn=tn, alerts=alerts,
                precision=ratio(tp, alerts), FAR=ratio(fp, alerts), POD=ratio(tp, tp+fn),
                CSI=ratio(tp, tp+fp+fn),
                HSS=ratio(2*(tp*tn-fp*fn), (tp+fn)*(fn+tn)+(tp+fp)*(fp+tn)))


def scan(y, p):
    """Arrays include the all-negative tail above the last threshold."""
    y, p = np.asarray(y, bool).ravel(), np.asarray(p, np.float32).ravel()
    if y.shape != p.shape or not len(y) or not np.all((0 <= p) & (p <= 1)):
        raise ValueError("标签与概率不对齐或概率越界")
    pos = int(y.sum())
    b = np.searchsorted(CUTS, p, side="right")
    def cumulative(groups):
        return np.bincount(groups, minlength=100)[::-1].cumsum()[::-1][1:]
    hit = cumulative(b[y])
    false = cumulative(b)-hit
    table = [metrics(t, f, pos-t, len(y)-pos-f, k/100)
             for k, (t, f) in enumerate(zip(hit.tolist(), false.tolist()), 1)]
    bi = b//10
    bins = np.bincount(bi, minlength=10).tolist()
    ps = np.bincount(bi, weights=p, minlength=10)
    ys = np.bincount(bi[y], minlength=10)
    err = float(np.abs(ps-ys).sum()/len(y))
    quality = dict(n=len(y), positives=pos, prevalence=pos/len(y), ece=err,
                   brier=float(np.mean((p.astype(np.float64)-y)**2)),
                   bins=[dict(n=n, mean=ratio(float(ps[i]), n), frequency=ratio(int(ys[i]), n))
                         for i, n in enumerate(bins)])
    return table, quality


def points(table, floor_tp=None):
    # Truth is identical within each paired head, so comparison by TP is exact.
    best = max(table, key=lambda r: (r["CSI"] if r["CSI"] is not None else -1, -r["threshold"]))
    required = best["tp"] if floor_tp is None else floor_tp
    if best["POD"] is None:
        return best, None, "无正样本，POD 未定义"
    choices = [r for r in table if r["alerts"] and r["tp"] >= required]
    if not choices:
        return best, None, "无告警" if not any(r["alerts"] for r in table) else "未达到逐头 POD 下限"
    return best, min(choices, key=lambda r: (r["FAR"], -r["CSI"], r["threshold"])), None


def mean_all(values):
    return sum(values)/len(values) if values and None not in values else None


def summarize(heads):
    # A single missing head invalidates the full-domain mean.
    result = {k: mean_all([r[k] for r in heads]) for k in QUAL}
    result["feasible"] = sum(r["matched"] is not None for r in heads)
    result["heads"] = len(heads)
    for mode in ("best", "matched"):
        for k in RATES:
            values = [h[mode][k] if h[mode] else None for h in heads]
            result[mode+"_"+k] = mean_all(values)
    return result


def decision(candidate, baseline):
    if any(r["matched_precision"] is None or r["feasible"] != r["heads"] for r in candidate):
        return "逐头检出下限未全部满足"
    diff = [a["matched_precision"]-b["matched_precision"] for a, b in zip(candidate, baseline)]
    if min(diff) < 0 or sum(diff) <= 0:
        return "配对精确率未稳定提高"
    if sum(r["best_CSI"] for r in candidate) < sum(r["best_CSI"] for r in baseline):
        return "平均 CSI 下降"
    return "达标"


def pick(pairs):
    reasons = {v: decision(rows, pairs["ref"]) for v, rows in pairs.items()
               if v not in ("ref", "rate", "persist")}
    eligible = [v for v, why in reasons.items() if why == "达标"]
    def rank(v):
        return (-sum(r["matched_precision"] for r in pairs[v]),
                -sum(r["best_CSI"] for r in pairs[v]), sum(r["seconds"] for r in pairs[v]), v)
    return min(eligible, key=rank) if eligible else "ref", reasons
