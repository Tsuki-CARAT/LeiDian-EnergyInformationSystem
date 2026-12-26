"""Post-build diagnostics. Never feed this report back into feature generation."""
import numpy as np

from source_checks import WEATHER, check, dump
from training_features import make_masks


def distribution(values):
    x = np.ascontiguousarray(values).ravel()
    if not x.size:
        return None
    check(np.isfinite(x).all(), "特征含非有限值")
    lo, q1, median, q3, hi = np.percentile(x, [0, 25, 50, 75, 100]).tolist()
    width = q3 - q1
    tails = None if not width else int(np.count_nonzero(
        (x < q1-1.5*width) | (x > q3+1.5*width)))
    return dict(min=lo, q25=q1, median=median, q75=q3, max=hi,
                mean=float(x.mean(dtype=np.float64)), std=float(x.std(dtype=np.float64)),
                zero_rate=1-np.count_nonzero(x)/x.size, n=x.size, constant=lo == hi,
                outside_iqr_fences=tails)


def proxy_summary(weather):
    seen = np.isfinite(weather).any(axis=-1)
    changed = seen != seen[0]
    return dict(cells=int(seen[0].sum()), total=seen[0].size, hours=len(seen),
                changed_cells=int(changed.any(axis=0).sum()),
                changed_hours=int(changed.any(axis=(1, 2)).sum()))


def coverage_svg(path, mask):
    rows, cols = mask.shape
    squares = "".join(f"M{x} {rows-1-y}h1v1h-1z" for y, x in np.argwhere(mask))
    path.write_text(f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 780 820" width="780" height="820">
<title>首小时气象覆盖代理，西南原点</title>
<rect width="780" height="820" fill="white"/>
<g font-family="Microsoft YaHei, sans-serif" fill="#13314b">
<text x="35" y="44" font-size="25" font-weight="bold">首小时气象观测覆盖</text>
<text x="35" y="78" font-size="17">蓝绿为有观测格，灰色为未覆盖格。缺测原因无法判定。</text>
<text x="690" y="47" font-size="20">北 ↑</text>
<g transform="translate(35 100) scale(10)">
<rect width="{cols}" height="{rows}" fill="#e0e6ed"/>
<path d="{squares}" fill="#107d7b"/></g>
<text x="35" y="784" font-size="17">西南原点 (0, 0)　　覆盖 {mask.sum()} / {mask.size} 格</text>
<text x="652" y="784" font-size="17">列向东 →</text>
</g></svg>""", encoding="utf-8")


def correlations(train, names):
    # Center in float64 and accumulate blockwise to bound memory.
    sums = np.zeros((len(names), len(names)))
    means = train.mean(axis=(0, 1, 2), dtype=np.float64)
    for start in range(0, len(train), 32):
        x = train[start:start+32].reshape(-1, len(names)) - means
        sums += x.T @ x
    norm = np.sqrt(sums.diagonal())
    divisor = np.outer(norm, norm)
    corr = np.divide(sums, divisor, out=np.zeros_like(sums), where=divisor > 0)
    return {name: {col: float(corr[i, j]) if divisor[i, j] else None
                   for j, col in enumerate(names)} for i, name in enumerate(names)}


def audit_features(out, weather, config):
    features = np.load(out / "features.npy", mmap_mode="r")
    names = [c["name"] for c in config["columns"]]
    masks = make_masks()
    with np.load(out / "origins.npz") as idx:
        for name, mask in masks.items():
            check(np.array_equal(mask, idx[name]), f"{name} 起报掩码不一致")
        check(np.array_equal(idx["valid"], np.logical_or.reduce(list(masks.values()))),
              "有效样本掩码与分段不符")
    coverage = proxy_summary(weather)
    proxy = np.isfinite(weather[0]).any(axis=-1)
    first, stop = config["ranges"]["train"]
    check((features[first:, :, :, names.index("land_proxy")] == proxy).all(), "覆盖代理随未来数据变化")
    coverage_svg(out / "coverage.svg", proxy)
    corr = correlations(features[first:stop], names)
    pairs = [(a, b, corr[a][b]) for i, a in enumerate(names) for b in names[i+1:]
             if corr[a][b] is not None and abs(corr[a][b]) >= .95]
    lines = ["# 特征质量复核", "",
             f"首小时有观测 {coverage['cells']} / {coverage['total']} 格。核对 {coverage['hours']} 小时，"
             f"有 {coverage['changed_hours']} 小时与首小时覆盖不同，涉及 {coverage['changed_cells']} 格。"
             "任一要素有值即记为覆盖。该代理无法区分海域和观测盲区，未使用真实地理信息。",
             "", "![气象覆盖代理](coverage.svg)", "",
             "逐段只统计有效起报点。所有格点等权，标准差按总体计算。"
             "尾部数统计超出四分位数上下各 1.5 倍四分位距的点，四分位距为零时记作 —。"
             "极端雷暴可能产生真实尾部值，保留原值。测试段仅供审计。",
             "", "训练段绝对 Pearson 相关系数达到 0.95 的特征对如下。常量列相关系数留空。", ""]
    lines.extend([f"- {a} 与 {b}　{v:.5f}" for a, b, v in pairs] or ["无。"])
    stats, imputation = {}, {}
    for split, (a, b) in config["ranges"].items():
        block = features[a:b]
        check(np.array_equal(np.flatnonzero(masks[split]), np.arange(a, b)), "特征配置范围错误")
        stats[split] = {n: distribution(block[..., i]) for i, n in enumerate(names)}
        constant = [n for n, s in stats[split].items() if s["constant"]]
        lines.extend(["", f"## {split} · {b-a} 个有效起报", "",
                      "常量列为 " + ("、".join(constant) or "无") + "。", "",
                      "|列|均值|标准差|最小|P25|P50|P75|最大|零比例|尾部数|",
                      "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"])
        for name, s in stats[split].items():
            row = [f"{s[k]:.5g}" for k in ("mean", "std", "min", "q25", "median", "q75", "max")]
            tail = s["outside_iqr_fences"]
            lines.append(f"|{name}|" + "|".join(row) + f"|{s['zero_rate']:.3%}|{tail if tail is not None else '—'}|")
        lines.extend(["", "气象按每个起报对应的上一完整小时计数，填补前仅统计实测值。", "",
                      "|要素|缺测率|填补值|实测均值|填后均值|实测标准差|填后标准差|",
                      "|---|---:|---:|---:|---:|---:|---:|"])
        imputation[split] = {}
        for j, name in enumerate(WEATHER):
            raw = weather[np.arange(a, b)//4-1, :, :, j]
            missing = np.isnan(raw)
            check(np.array_equal(missing, block[..., names.index(name+"_missing")]), f"{name} 缺测标志错误")
            fill = config["fill_means"][name]
            check(np.array_equal(np.where(missing, np.float32(fill), raw), block[..., names.index(name)]),
                  f"{name} 填补或时间错位")
            before, after = distribution(raw[~missing]), stats[split][name]
            imputation[split][name] = dict(observed=before, missing_rate=float(missing.mean()), fill=fill)
            mean, std = (f"{before[k]:.5g}" if before else "—" for k in ("mean", "std"))
            lines.append(f"|{name}|{missing.mean():.3%}|{fill:.5g}|{mean}|{after['mean']:.5g}|{std}|{after['std']:.5g}|")
    dump(out / "feature_quality.json", dict(coverage=coverage, distributions=stats,
         weather=imputation, train_correlations=corr, correlated_pairs=pairs))
    (out / "feature_quality.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    return coverage
