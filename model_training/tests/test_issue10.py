import sys
from pathlib import Path
import unittest
import json

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from issue10_calibration import (apply, fit_all, points, scan, direct, rank_stats, frame_check,
                                 score, assess, METHODS, LATER, best_probability)
from issue10_validate import accept_blend
from issue10_sensitivity import fine_cut


class PhaseOne(unittest.TestCase):
    def setUp(self):
        self.p = np.array([[.1, .2, .3, .4, .5, .6, .7, .8]], np.float32)
        self.y = np.array([[0, 0, 1, 0, 1, 0, 1, 1]], bool)

    def test_serialized_monotone(self):
        params = json.loads(json.dumps(fit_all(self.p, self.y)))
        for m in METHODS:
            p = apply(self.p, m, params[m])
            self.assertTrue((np.diff(p) >= 0).all())
        np.testing.assert_array_equal(apply(self.p, "raw", params["raw"]), self.p)
        np.testing.assert_allclose(apply(np.array([0, .4, 1]), "isotonic", params["isotonic"]),
                                   [0, .5, 1])

    def test_invalid(self):
        with self.assertRaises(ValueError):
            apply(self.p, "isotonic", {"x": [0, 1], "y": [1, 0]})
        with self.assertRaises(ValueError):
            apply(self.p, "platt", [-1, 0])
        with self.assertRaises(ValueError):
            fit_all(self.p, ~np.zeros_like(self.y))
        with self.assertRaises(ValueError):
            assess(self.p, self.y, .1, False, "cpu")
        with self.assertRaises(ValueError):
            apply(np.array([np.nan]), "raw", [1, 0])

    def test_late_labels_do_not_select(self):
        p, y = (np.tile(x, (220, 1)) for x in (self.p, self.y))
        a = score(p, y, .4, True, False, "cpu")
        y[LATER:] = ~y[LATER:]
        b = score(p, y, .4, True, False, "cpu")
        for m in METHODS:
            self.assertEqual(a[m]["params"], b[m]["params"])
            self.assertEqual(a[m]["scan"], b[m]["scan"])
            self.assertNotEqual(a[m]["brier"], b[m]["brier"])

    def test_hand_and_undefined(self):
        # p >= 0.5: TP=3, FP=1, FN=1, TN=3.
        row = direct(self.p, self.y, .5)
        for k, v in dict(tp=3, fp=1, fn=1, tn=3, CSI=.6, POD=.75,
                         FAR=.25, HSS=.5, precision=.75).items():
            self.assertEqual(row[k], v)
        zeros = direct(self.p, np.zeros_like(self.y), .99)
        for k in ("CSI", "POD", "FAR", "HSS", "precision"):
            self.assertIsNone(zeros[k])

    def test_ties_and_scan_audit(self):
        p = np.full_like(self.p, .5)
        table, _ = scan(self.y, p)
        self.assertEqual(points(table)[0]["threshold"], .01)
        self.assertEqual(rank_stats(p, self.y, table), .5)
        table[49]["fp"] += 1
        with self.assertRaises(ValueError):
            rank_stats(p, self.y, table)
        self.assertEqual(frame_check(self.p)["alerts"], [8, 1])

    def test_paired_gate(self):
        a = dict(CSI=.05, late_CSI=.04, late_POD=.4)
        b = dict(a, CSI=.06)
        self.assertTrue(accept_blend([(a, b), (a, b)]))
        self.assertFalse(accept_blend([(a, b), (a, dict(b, late_POD=.39))]))
        self.assertFalse(accept_blend([(a, b)]))
        s = {m: dict(brier=.1, ece=.2) for m in METHODS}
        self.assertEqual(best_probability(s), "raw")
        s["platt"]["ece"] = .1
        self.assertEqual(best_probability(s), "platt")

    def test_fine_grid_and_low_tie(self):
        p = np.array([.031, .032, .032], np.float32)
        y = np.array([False, True, True])
        self.assertEqual(fine_cut(p, y), .032)
        self.assertEqual(fine_cut(np.full_like(p, .2), y), .001)
        with self.assertRaises(ValueError):
            fine_cut(p, np.zeros_like(y))
