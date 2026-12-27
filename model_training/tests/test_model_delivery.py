"""Model evidence and synthetic (mock) validation checks."""

import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from forecast_check import targets
from line_hits import diagnostic, summarize
from line_risk import Line
from model_delivery import FROZEN, OUT, check_metrics, loss_report, read, sha


def test_hit_miss_duplicate_and_boundary():
    p = np.zeros((1, 4615))
    p[0, :3] = [0.5, 0.35, 0.20]
    n = np.zeros((5, 4615), dtype=int)
    n[3, 0] = 4
    n[4, 1] = 1
    y = targets(n, n, 1, (0, 4))[0] > 0
    lines = [Line("mockA", 10, 0, (0, 0)), Line("mockB", 10, 0, (1,)), Line("mockC", 10, 0, (2,))]
    totals = summarize([diagnostic(p, y, lines)])
    assert totals["红"]["hits"] == 1 and totals["橙"]["misses"] == 1
    assert totals["合计"] == dict(alerts=2, hits=1, misses=1, hit_rate=0.5)
    assert summarize([diagnostic(p * 0, y, lines)])["合计"]["hit_rate"] is None
    with pytest.raises(ValueError, match="未对齐"):
        diagnostic(p, y[:, :-1], lines)


def test_threshold_and_metric_tampering():
    data = read(OUT / "metrics.json")
    lock = read(FROZEN / "manifest.json")
    assert check_metrics(lock, data) == 408
    p = data["splits"]["test"]["1h_24"]["heads"][0]["methods"]["raw"]["point"]
    saved = p["threshold"]
    p["threshold"] += 0.01
    with pytest.raises(ValueError, match="阈值"):
        check_metrics(lock, data)
    p["threshold"] = saved
    p["fp"] += 1
    with pytest.raises(ValueError, match="样本数"):
        check_metrics(lock, data)


def test_missing_and_corrupt_input(tmp_path):
    path = tmp_path / "mock.json"
    for load in (read, sha):
        with pytest.raises(ValueError, match="缺少交付文件"):
            load(path)
    path.write_text("{", encoding="utf8")
    with pytest.raises(ValueError, match="交付文件损坏"):
        read(path)


def test_bad_probability_evidence():
    data = read(OUT / "metrics.json")
    lock = read(FROZEN / "manifest.json")
    row = data["splits"]["validation"]["1h_3h"]["heads"][1]["methods"]["isotonic"]
    original = row["ece"]
    row["ece"] = 1.0
    with pytest.raises(ValueError, match="分箱校准误差"):
        check_metrics(lock, data)
    row["ece"] = original
    row["bss"] += 0.1
    with pytest.raises(ValueError, match="BSS"):
        check_metrics(lock, data)


def test_extension_requires_two_seeds():
    lock = read(FROZEN / "manifest.json")
    data = read(OUT / "loss_extension.json")
    assert loss_report(lock, data) == (OUT / "loss_extension.md").read_text(encoding="utf8")
    rows = data["products"]["1h_3h"]["rows"]
    rows[1]["seed"] = rows[0]["seed"]
    with pytest.raises(ValueError, match="缺种子"):
        loss_report(lock, data)


def test_causal_and_distribution_gradients():
    import torch
    from loss_extension import BINS, binary, causal_probe, regression

    assert causal_probe()["prefix_change"] == 0
    for name, n in [("DFL", len(BINS)), ("NB", 2), ("Gamma", 2), ("L1", 1)]:
        z = torch.zeros(3, n, requires_grad=True)
        loss, p = regression(
            z, torch.tensor([1.0, 5.0, 13.0]), name, torch.tensor(BINS, dtype=torch.float32)
        )
        loss.backward()
        assert (p > 0).all() and torch.isfinite(z.grad).all() and z.grad.abs().sum() > 0
    for name in ("focal", "bce", "weighted", "tversky", "dice"):
        z = torch.zeros(4, requires_grad=True)
        binary(z, torch.tensor([0.0, 0.0, 0.0, 1.0]), name, torch.tensor(1.5)).backward()
        assert z.grad[3] < 0 < z.grad[0]
