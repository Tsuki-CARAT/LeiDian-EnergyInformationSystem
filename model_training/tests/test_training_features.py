import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from source_checks import GRID, TABLES, verify_sources, compare_grid
from training_features import (frame, position, weather_fit, validate_origins,
                               columns, make_masks)
from build_lightning_products import build_product_labels
from taskbook_split import BOUNDARIES
from feature_quality import proxy_summary, distribution, correlations


class TrainingInputs(unittest.TestCase):
    def setUp(self):
        self.counts = np.zeros((40, *GRID), np.uint32)
        self.current = np.zeros_like(self.counts, dtype=np.float32)
        self.weather = np.ones((10, *GRID, 5), np.float32)

    def features(self, t=28):
        return frame(t, self.counts, self.current, self.weather,
                     weather_fit(self.weather), position())

    def test_change_all_future_observations(self):
        a = self.features()
        self.counts[28:] = 999
        self.current[28:] = 999
        self.weather[7:] = 999
        np.testing.assert_array_equal(self.features(), a)
        self.assertFalse(np.array_equal(self.features(32), a))

    def test_spatial_edge_disk_and_windows(self):
        self.counts[[3, 4, 16, 24, 27], 0, 0] = [100, 8, 4, 2, 1]
        self.counts[27, 3, 4] = 11
        self.counts[27, 4, 4] = 17
        self.current[27, 0, 0] = 23
        a = self.features()
        self.assertEqual(len(columns()), a.shape[-1])
        np.testing.assert_array_equal(a[0, 0, :8], [1, 3, 7, 15, 23, 3, 3, 14])
        self.assertAlmostEqual(a[0, 0, 8], 3/4615)
        np.testing.assert_array_equal(a[-1, -1, 20:22], [1, 1])
        self.assertEqual(a[32, 35, 22], 0)
        self.counts[27] = 1
        b = self.features()
        np.testing.assert_array_equal(b[32, 35, 5:8], [9, 25, 81])

    def test_missing_not_zero_and_previous_hour(self):
        self.weather[0, 0, 0] = np.nan
        self.weather[6, 0, 0] = [np.nan, 0, 12, 13, 14]
        self.weather[7:] = 22
        x = self.features(31)[0, 0]
        np.testing.assert_array_equal(x[9:20], [1, 0, 12, 13, 14, 1, 0, 0, 0, 0, 0])
        self.assertEqual(self.features(32)[0, 0, 9], 22)
        with self.assertRaisesRegex(ValueError, "历史不足"):
            self.features(23)

    def test_random_indices_and_leaks_are_rejected(self):
        masks = make_masks()
        self.assertEqual([int(m.sum()) for m in masks.values()], [1887, 334, 336])
        for name, mask in masks.items():
            idx = np.flatnonzero(mask)
            self.assertGreaterEqual(idx[0], BOUNDARIES[name][0])
            self.assertEqual(idx[-1]+96, BOUNDARIES[name][1])
            with self.assertRaisesRegex(ValueError, "随机"):
                validate_origins(np.random.default_rng(6).permutation(idx), idx-1, name)
            with self.assertRaisesRegex(ValueError, "起报"):
                validate_origins(idx, idx, name)

    def test_equal_totals_do_not_mask_misalignment(self):
        a = self.counts
        a[0, 0, 1] = 1
        with self.assertRaisesRegex(ValueError, "逐格对账失败"):
            compare_grid(a, np.roll(a, 1, axis=0))

    def test_missing_and_corrupt_sources(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = root / "checks.json"
            digest = hashlib.sha256(b"a\n").hexdigest()
            manifest.write_text(json.dumps(dict.fromkeys(TABLES, digest)), encoding="utf8")
            with self.assertRaisesRegex(ValueError, "缺少文件"):
                verify_sources(root, manifest)
            for name in TABLES:
                (root / name).write_bytes(b"a\r\n")
            verify_sources(root, manifest)
            (root / name).write_bytes(b"b\n")
            with self.assertRaisesRegex(ValueError, "校验失败"):
                verify_sources(root, manifest)

    def test_all_label_boundaries_and_joint_or(self):
        x = np.zeros((2880, *GRID), np.uint8)
        # One isolated pulse per cell, including t+0,3,4,11,12,95,96.
        for i in range(97):
            x[i].flat[i] = 1
        x[2878, -1, -1] = 1
        labels = build_product_labels(x)
        for name, width, heads in (("1h_24", 4, 24), ("3h_8", 12, 8)):
            packed = labels[f"labels_{name}_packed"]
            bits = np.unpackbits(packed[:, 0], axis=1, count=97, bitorder="little")
            for h in range(heads):
                np.testing.assert_array_equal(np.flatnonzero(bits[h]), np.arange(h*width, (h+1)*width))
            self.assertTrue(np.unpackbits(packed[-1, -1], bitorder="little")[4614])
        hourly = labels["labels_1h_24_packed"]
        joint = labels["labels_1h_3h_packed"]
        np.testing.assert_array_equal(joint[0], hourly[0])
        np.testing.assert_array_equal(joint[1], hourly[0] | hourly[1] | hourly[2])

class QualityChecks(unittest.TestCase):
    def test_partial_weather_and_transient_gaps(self):
        weather = np.ones((3, 2, 2, 5))
        weather[0, 0, 0, 1:] = np.nan
        weather[1:, 1, 0] = np.nan
        stats = proxy_summary(weather)
        self.assertEqual((stats["cells"], stats["changed_cells"], stats["changed_hours"]), (4, 1, 2))

    def test_sparse_tails_and_constant_correlation(self):
        values = np.zeros((10, 1, 1, 3))
        values[-1, 0, 0, 0] = 5
        values[..., 1] = 1 - values[..., 0]
        stats = distribution(values[..., 0])
        self.assertEqual(stats["zero_rate"], .9)
        self.assertIsNone(stats["outside_iqr_fences"])
        corr = correlations(values, ["a", "b", "constant"])
        self.assertAlmostEqual(corr["a"]["b"], -1)
        self.assertIsNone(corr["a"]["constant"])
        with self.assertRaisesRegex(ValueError, "非有限"):
            distribution(np.array([1, np.inf]))
