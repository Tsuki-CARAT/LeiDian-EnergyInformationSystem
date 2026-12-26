"""Exploratory validation diagnostic; do not change the primary index or fit on late data."""
import numpy as np

from issue10_validate import (base, OUT, LINES, inputs, observations, labels, digest, replay,
                              FIRST, LATER, direct, apply, METHODS)


def fine_cut(p, y):
    cuts = np.arange(1, 1000, dtype=np.float32)/1000
    pos, neg = np.sort(p[y]), np.sort(p[~y])
    if not pos.size:
        raise ValueError("前段无正样本")
    hit = len(pos) - np.searchsorted(pos, cuts)
    false = len(neg) - np.searchsorted(neg, cuts)
    return (int(np.argmax(hit/(len(pos)+false)))+1)/1000


def main():
    cfg = base.read(OUT/"validation_index.json")
    x, archive = inputs(cfg)
    products = {}
    with archive:
        for line in LINES:
            spec = cfg["products"][line]
            path = OUT/f"{line}.json"
            base.require(digest(path) == spec["results_sha256"], "验证记录变化")
            data = base.read(path)
            obs = observations(archive) if spec["extra_input"] else None
            prob = replay(line, spec, x, obs)
            _, ys = labels(archive, line)
            rows = []
            for p, y, h in zip(prob, ys, data["heads"], strict=True):
                for method in METHODS:
                    old = h["transfer"][method]
                    q = apply(p, method, old["params"])
                    cut = fine_cut(q[:FIRST], y[:FIRST])
                    early = direct(q[:FIRST], y[:FIRST], cut)
                    base.require(early["CSI"] >= old["fit_best"]["CSI"], "细扫未覆盖原网格")
                    late = direct(q[LATER:], y[LATER:], cut)
                    rows.append(dict(head=h["head"], method=method, coarse=old["point"],
                                     fine=late, early=early))
                    if line == "1h_3h":
                        print(h["head"], method, cut, late, flush=True)
            products[line] = rows
            for m in METHODS:
                subset = [r for r in rows if r["method"] == m]
                print(line, m, {k: np.mean([r["fine"][k] for r in subset]).item()
                                for k in ("CSI", "POD", "fp", "fn")}, flush=True)
    base.save(OUT/"sensitivity.json", dict(validation_only=True, products=products,
                                          source=digest(OUT/"validation_index.json")))


if __name__ == "__main__":
    main()
