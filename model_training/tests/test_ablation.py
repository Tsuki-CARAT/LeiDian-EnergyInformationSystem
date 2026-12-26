import importlib
import sys
import unittest
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import ablation_report as report

experiment = importlib.import_module("03_train_experiment")
base = experiment.base


class AblationTests(unittest.TestCase):
    def test_same_initial_shared_layers(self):
        torch.manual_seed(2026)
        original = base.RiskNet(2)
        torch.manual_seed(2026)
        dense = base.RiskNet(2, dense=True)
        for key, p in original.state_dict().items():
            if not key.startswith("moe."):
                torch.testing.assert_close(dense.state_dict()[key], p, atol=0, rtol=0)
        logits, counts, peaks, load, aux = dense(torch.randn(1, 4, 25, 65, 71))
        self.assertEqual(load.numel(), 0)
        self.assertEqual(aux.item(), 0.)
        (logits.mean()+counts.mean()+peaks.mean()).backward()
        self.assertTrue(all(t.grad is not None and torch.isfinite(t.grad).all() for t in dense.parameters()))

    def test_only_eight_channels_change(self):
        x = np.arange(100, dtype=np.float32).reshape(1, 2, 2, 25)
        copy = x.copy()
        a = base.transform(x, "log")
        np.testing.assert_array_equal(x, copy)
        np.testing.assert_array_equal(a[..., :8], np.log1p(x[..., :8]))
        np.testing.assert_array_equal(a[..., 8:], x[..., 8:])
        np.testing.assert_array_equal(base.transform(x, "base"), base.transform(x, "dense"))

    def test_future_mutation_cannot_change_training(self):
        x = np.random.default_rng(19).random((32, 2, 2, 25), dtype=np.float32)
        split = {"train": (4, 16), "validation": (22, 28)}
        for v in experiment.VARIANTS:
            y = x.copy()
            a, stats = base.inputs(y, split, "cpu", variant=v)
            y[16:] = 10000
            b, new_stats = base.inputs(y, split, "cpu", variant=v)
            self.assertEqual(stats, new_stats)
            torch.testing.assert_close(a["train"][0], b["train"][0])
            torch.testing.assert_close(base.history(a["train"], 0, 1)[0, 0], a["train"][0][0])

    def test_architecture_probe(self):
        proof = experiment.probe("cpu")
        self.assertEqual(proof["merged"], [2, 18, 18, 32])
        self.assertEqual(proof["windows"], [18, 36, 32])
        self.assertLess(proof["gate_error"], 1e-6)
        self.assertGreater(proof["aux_grad_norm"], 0)


class SelectionTests(unittest.TestCase):
    def summary(self):
        return {"prefix": "trial", "rows": [
            dict(product=p, variant=v, seed=seed, epoch=3, CSI=.4, thresholds=[.1],
                 sha256="fixture", version="example")
            for p in report.PRODUCTS for v in report.VARIANTS for seed in report.SEEDS]}

    def test_select_by_mean_then_lock_first_seed(self):
        data = self.summary()
        rows = report.paired(data, "1h_24", "log")
        rows[0]["CSI"], rows[1]["CSI"] = .3, .7
        selected = report.select(data)
        self.assertEqual(selected["1h_24"]["variant"], "log")
        self.assertEqual(selected["1h_24"]["seed"], 2026)
        self.assertEqual(selected["3h_8"]["variant"], "base")

    def test_missing_replica_blocks_report(self):
        data = self.summary()
        data["rows"].pop()
        with self.assertRaisesRegex(ValueError, "随机种子"):
            report.select(data)
