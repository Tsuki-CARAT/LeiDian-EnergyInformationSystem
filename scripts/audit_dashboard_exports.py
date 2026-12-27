"""Independent audit of local dashboard exports against raw CSV, by origin and head."""

import csv
import hashlib
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "02_原始数据"
BASE = datetime(2026, 6, 1)
N = 65 * 71


def rows(name):
    with (DATA / name).open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def load(path):
    return json.loads(path.read_bytes())


def audit():
    grid = {
        int(r["cell_id"])
        for r in rows("grid_2km.csv")
        if int(r["row"]) * 71 + int(r["col"]) == int(r["cell_id"])
    }
    assert grid == set(range(N))
    lines = {r["line_id"]: r for r in rows("lines.csv")}
    towers = {key: [] for key in lines}
    for row in rows("towers.csv"):
        cell = int(row["cell_id"])
        assert cell in grid and row["in_grid"] == "1"
        towers[row["line_id"]].append(cell)
    windows = [[] for _ in range(2880)]
    outside = Counter()
    for row in rows("lightning_points_202606.csv"):
        dt = datetime.fromisoformat(row["time"])
        i = (dt - BASE) // timedelta(minutes=15)
        assert 0 <= i < len(windows)
        if row["in_grid"] != "1":
            outside[i] += 1
            continue
        cell = int(row["cell_id"])
        assert cell in grid and cell == int(row["row"]) * 71 + int(row["col"])
        windows[i].append((dt, cell, float(row["current_ka"])))
    totals = Counter()
    selected = {}
    for directory in (
        ROOT / "results/forecast_history/2026-06-23",
        ROOT / "results/forecast_exports",
    ):
        index = load(directory / "index.json")
        for entry in index["entries"]:
            meta = entry["identity"]
            stem = entry["stem"]
            key = meta["product"]
            head = meta["head"]
            dt = datetime.fromisoformat(meta["frame_time"]).replace(tzinfo=None)
            i = (dt - BASE) // timedelta(minutes=15)
            step = 12 if key == "3h_8" or (key == "1h_3h" and head == 2) else 4
            lo = i if key == "1h_3h" else i + (head - 1) * step
            hi = lo + step
            for name, j in [("valid_start", lo), ("valid_end", hi)]:
                assert datetime.fromisoformat(meta[name]).replace(
                    tzinfo=None
                ) == BASE + j * timedelta(minutes=15)
            pieces = []
            for suffix, digest in [
                ("frame", meta["frame_sha256"]),
                ("sidecar", entry["sidecar_sha256"]),
                ("verification", stem.split("-")[-1]),
            ]:
                content = (directory / f"{stem}.{suffix}.json").read_bytes()
                assert hashlib.sha256(content).hexdigest().startswith(digest)
                pieces.append(json.loads(content))
            f, side, check = pieces
            assert f["is_mock"] is False and meta["stage"] == "frozen"
            assert meta == side["identity"] == check["identity"]
            assert f["model_version"] == meta["model_version"] and key == f["product"]
            p = np.asarray(f["probability_grid"]).ravel()
            assert p.size == N and np.all((p >= 0) & (p <= 1))
            events = [e for w in windows[lo:hi] for e in w]
            assert Counter(events) == Counter(
                (
                    datetime.fromisoformat(e["event_time"])
                    .astimezone(datetime.fromisoformat(meta["frame_time"]).tzinfo)
                    .replace(tzinfo=None),
                    e["cell_id"],
                    e["current_ka"],
                )
                for e in check["lightning_points"]
            )
            counts = np.bincount([e[1] for e in events], minlength=N)
            peaks = np.zeros(N, dtype=np.float32)
            for _, cell, ka in events:
                peaks[cell] = max(peaks[cell], abs(ka))
            assert np.array_equal(counts, np.ravel(check["actual_count"]))
            assert np.array_equal(peaks, np.ravel(check["actual_peak_ka"]))
            for name, field in [
                ("probability", p),
                ("conditional_count", side["conditional_count"]),
                ("conditional_peak_ka", side["conditional_peak_ka"]),
            ]:
                vals = np.ravel(field)
                assert vals.size == N and np.all(np.isfinite(vals) & (vals >= 0))
                assert np.array_equal(
                    1 + np.digitize(vals, check["grade_lower_bounds"][name]),
                    np.ravel(check["grades"][name]),
                )
            hit = p >= meta["threshold"]
            obs = counts > 0
            tp, fp, fn, tn = [
                int(np.sum(arr)) for arr in (hit & obs, hit & ~obs, ~hit & obs, ~hit & ~obs)
            ]
            metrics = dict(
                tp=tp,
                fp=fp,
                fn=fn,
                tn=tn,
                POD=tp / (tp + fn) if tp + fn else None,
                FAR=fp / (tp + fp) if tp + fp else None,
                CSI=tp / (tp + fn + fp) if tp + fn + fp else None,
            )
            assert metrics == check["metrics"]
            assert {r["line_id"] for r in side["risks"]} == lines.keys()
            for risk in side["risks"]:
                line = lines[risk["line_id"]]
                prob = p[towers[risk["line_id"]]]
                score = (
                    float(prob.mean())
                    * float(line["voltage_kv"])
                    / 10
                    * (1 + 0.04 * min(5, int(line["historical_fault_count"])))
                )
                assert len(prob) == int(line["tower_count"]) == risk["tower_count"]
                assert abs(risk["risk_score"] - score) < 1e-7
                assert int(sum(prob >= 0.35)) == risk["exposed_towers"]
                assert risk["risk_level"] == "蓝黄橙红"[sum(score >= t for t in (0.2, 0.35, 0.5))]
                totals[risk["risk_level"]] += 1
            totals[key] += 1
            if key == "1h_24" and head == 1 and dt == datetime(2026, 6, 23, 18, 15):
                selected = dict(
                    observations=len(windows[i]),
                    positive=sum(e[2] > 0 for e in windows[i]),
                    negative=sum(e[2] < 0 for e in windows[i]),
                    window_events=len(events),
                    max_ka=float(peaks.max()),
                    active=int(obs.sum()),
                    predicted=int(hit.sum()),
                    peak_probability=float(p.max()),
                    metrics=metrics,
                    exposure=sum(r["exposed_towers"] for r in side["risks"]),
                )
    report = dict(
        in_grid=sum(map(len, windows)),
        outside=sum(outside.values()),
        lines=len(lines),
        towers=sum(map(len, towers.values())),
        checked=totals,
        frame=selected,
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    audit()
