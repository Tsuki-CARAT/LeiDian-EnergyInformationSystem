import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import torch

HERE = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(HERE))
import train_heads
from risk_swin import RiskNet, TopTwo, attention_mask, windows
from taskbook_split import training_ranges
from train_heads import binary_metrics

spec = importlib.util.spec_from_file_location("trainer", HERE / "02_train_model.py")
trainer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(trainer)


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        torch.manual_seed(2026)
        torch.set_num_threads(3)

    def test_swin_mask_and_merge(self):
        x = torch.arange(18*18).view(1, 18, 18, 1)
        self.assertEqual(windows(x).shape, (9, 36, 1))
        mask = attention_mask(3)
        self.assertFalse(mask.all(-1).any())
        # Last shifted window wraps from col 17 to col 0.
        self.assertTrue(mask[2, 2, 3])
        self.assertFalse(mask[2, 1, 2])
        self.assertTrue(attention_mask(0)[8, :, 30:].all())
        model = RiskNet(2)
        self.assertEqual(model.merge(torch.rand(2, 16, 36, 36)).shape, (2, 32, 18, 18))

    def test_routing_and_aux_gradient(self):
        moe = TopTwo()
        gates, load, aux = moe.route(torch.randn(2, 17, 18, 32))
        torch.testing.assert_close(gates.sum(-1), torch.ones_like(gates[..., 0]))
        self.assertTrue(((gates > 0).sum(-1) == 2).all())
        self.assertAlmostEqual(load.sum().item(), 1., places=6)
        aux.backward()
        self.assertGreater(moe.router.weight.grad.abs().sum().item(), 0)

    def test_three_independent_models(self):
        x = torch.randn(2, 4, 25, 65, 71)
        for n in [2, 8, 24]:
            model = RiskNet(n)
            logits, count, peak, _, aux = model(x)
            self.assertEqual(logits.shape, (2, n, 65, 71))
            self.assertTrue(torch.isfinite(logits.sigmoid()).all())
            (logits.mean()+count.mean()+peak.mean()+aux).backward()
            self.assertTrue(all(p.grad is not None and torch.isfinite(p.grad).all()
                                for p in model.parameters()))

    def test_history_and_split(self):
        split = trainer.origins_for(False)
        self.assertEqual(set(split), {"train", "validation"})
        self.assertEqual(split["train"], (24, 1911))
        self.assertLessEqual(split["validation"][1]-1+96, training_ranges()["test"][0])
        x = torch.arange(10)
        self.assertEqual(trainer.history((x, 0), 0, 2).tolist(), [[0, 0, 0, 0], [0, 0, 0, 1]])
        self.assertEqual(trainer.history((x, 3), 0, 1).tolist(), [[0, 1, 2, 3]])

    def test_count_and_peak_supervision(self):
        n = np.zeros((13, 65, 71), np.uint32)
        n[[0, 3, 4, 11, 12], 0, 0] = [2, 3, 1, 7, 99]
        bits = np.zeros((2, 1, 577), np.uint8)
        bits[:, 0, 0] = 1
        data = dict(lightning_count=n, max_abs_current_ka=n.astype(np.float32)*5,
                    labels_1h_3h_packed=bits)
        labels = trainer.targets(data, "1h_3h", 0, 1)
        torch.testing.assert_close(labels[0, 1:, :, 0, 0].expm1(), torch.tensor([[5., 13.], [15., 35.]]))
        bits[0, 0, 0] = 0
        with self.assertRaisesRegex(ValueError, "标签窗口"):
            trainer.targets(data, "1h_3h", 0, 1)

    def test_validation_threshold(self):
        y = np.array([0, 1, 0, 1], dtype=np.uint8)
        p = np.array([.03, .71, .68, .84], dtype=np.float32)
        result = trainer.validation_metrics(y, p)
        self.assertEqual(result["CSI"], max(binary_metrics(y, p, i/100)["CSI"] for i in range(1, 100)))

    def test_default_sgd_never_enters_test(self):
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            np.save(root/"x.npy", np.zeros((2784, 4615, 1), np.uint8))
            p = np.zeros((2, 2784, 577), np.uint8)
            p[:, :, 0] = 1
            np.savez(root/"y.npz", labels_1h_3h_packed=p)
            calls = []

            def guard(model, scaler, features, packed, head, start, end, batch):
                self.assertEqual((start, end), (2006, 2340))
                calls.append(head)
                return train_heads_original(model, scaler, features, packed, head, start, start+1, batch)

            train_heads_original = train_heads.predict_split
            args = ["sgd", "--features-npy", str(root/"x.npy"), "--labels-npz", str(root/"y.npz"),
                    "--feature-names", "x", "--output-dir", str(root/"out"), "--epochs", "1"]
            with patch.object(sys, "argv", args), patch.object(train_heads, "predict_split", guard), \
                 patch.object(train_heads, "PRODUCT_ARRAYS", {"1h_3h": ("labels_1h_3h_packed", 2)}), \
                 patch.object(train_heads, "training_ranges", return_value={"train": (24, 26),
                              "validation": (2006, 2340), "test": (2435, 2771)}):
                self.assertEqual(train_heads.main(), 0)
            self.assertEqual(calls, [0, 1])
            manifest = json.loads((root/"out/training_manifest.json").read_text())
            self.assertTrue(all("test" not in row for row in manifest["heads"].values()))
