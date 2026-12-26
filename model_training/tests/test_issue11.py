"""Synthetic (mock) records only. No GPU, weights, private frames or CSV package required."""
import importlib
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_issue11
from forecast_check import grades, observations, score, stamp, targets, window
from line_risk import Line, inventory, rank, sensitivity

export = importlib.import_module("04_line_risk")


class MockRiskTests(unittest.TestCase):
    def test_thresholds_and_history_cap(self):
        grid = np.zeros((65, 71))
        grid[0, :5] = [.2, .35, .5, .19, 1.]
        lines = [Line(str(i), 10, 0, (i,)) for i in range(4)]
        lines.append(Line("cap", 20, 8, (4,)))
        rows = rank(grid, lines)
        self.assertEqual([r["risk_level"] for r in rows], list("红红橙黄蓝"))
        self.assertEqual([r["exposed_towers"] for r in rows], [1, 1, 1, 0, 0])
        self.assertEqual(rows[0]["risk_score"], 2.4)

    def test_mock_duplicate_cells_and_ties(self):
        grid = np.zeros((65, 71))
        grid[-1, -1] = .75
        rows = rank(grid, [Line(k, 10, 0, (0, 4614, 4614)) for k in "BA"])
        self.assertEqual(rows[0]["line_id"], "A")
        self.assertEqual(rows[0]["tower_prob_mean"], .5)
        self.assertEqual(rows[0]["exposed_towers"], 2)

    def test_mock_sensitivity(self):
        fields = np.zeros((1, 4615))
        fields[0, :10] = .5
        fields[0, 10] = .2
        lines = [Line("mock", 10, 0, tuple(range(12)))]
        values, maxima, high = sensitivity(fields, lines)
        self.assertEqual(values.tolist(), [[0, 1, 10], [1, 0, 10], [0, 1, 11],
                                          [0, 1, 10], [0, 1, 10], [0, 0, 10], [1, 0, 10]])
        self.assertEqual(high, .5)
        self.assertAlmostEqual(maxima[0], 5.2 / 12)
        self.assertEqual(maxima[1], .5)

    def test_mock_bad_input(self):
        for value in (float("inf"), float("nan"), -.01, 1.01):
            with self.assertRaises(ValueError):
                rank(np.full((65, 71), value), [])
        with self.assertRaises(ValueError):
            rank(np.zeros((71, 65)), [])

    def test_mock_inventory(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "lines.csv").write_text(
                "line_id,voltage_kv,historical_fault_count,tower_count\nmock,10,2,2\n")
            header = "tower_id,line_id,grid_row,grid_col,cell_id,in_grid\n"
            first = "A,mock,1,0,71,1\n"
            for invalid in ("", first, "B,mock,1,0,1,1\n", "B,no,1,0,71,1\n", "B,mock,1,0,71,0\n"):
                (folder / "towers.csv").write_text(header + first + invalid)
                with self.assertRaises(ValueError):
                    inventory(folder)
            (folder / "towers.csv").write_text(header + first + "B,mock,1,0,71,1\n")
            self.assertEqual(inventory(folder)[0].cells, (71, 71))


class MockFrameTests(unittest.TestCase):
    def test_windows(self):
        self.assertEqual(window("1h_24", 24), (92, 96))
        self.assertEqual(window("3h_8", 8), (84, 96))
        self.assertEqual(window("1h_3h", 1), (0, 4))
        self.assertEqual(window("1h_3h", 2), (0, 12))
        for product, i in (("1h_3h", 3), ("3h_8", 0), ("unknown", 1)):
            with self.assertRaises(ValueError):
                window(product, i)

    def test_mock_points_and_half_open_windows(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "mock.csv"
            path.write_text("time,current_ka,row,col,cell_id,in_grid\n"
                            "2026-06-01 00:00:00,5,1,0,71,1\n"
                            "2026-06-01 00:59:59.999,-12,1,0,71,1\n"
                            "2026-06-01 01:00:00,30,1,0,71,1\n"
                            "2026-06-01 00:59:00,88,1,0,71,0\n")
            counts, peaks, points = observations(path, 0, 5)
        n, k = targets(counts, peaks, 2, (0, 4))
        self.assertEqual(n[:, 71].tolist(), [2, 2])
        self.assertEqual(k[:, 71].tolist(), [12., 30.])
        self.assertEqual(points[3][0]["current_ka"], -12)
        with self.assertRaises(ValueError):
            targets(counts, peaks, 2, (0, 12))

    def test_mock_grade_boundaries(self):
        for key, boundaries in (("probability", [.2, .35, .5]),
                                ("conditional_count", [2, 5, 10]),
                                ("conditional_peak_ka", [10, 30, 60])):
            self.assertEqual(grades([0, *boundaries], key).tolist(), [1, 2, 3, 4])
            with self.assertRaises(ValueError):
                grades(None, key)
            with self.assertRaises(ValueError):
                grades([np.nan], key)

    def test_mock_score(self):
        result = score(np.array([.06, .03, .04, .12], np.float32),
                       np.array([True, False, True, False]), .06)
        self.assertEqual(result, dict(tp=1, fp=1, fn=1, tn=1, POD=.5, FAR=.5, CSI=1/3))
        empty = score(np.zeros(1), np.array([False]), .5)
        self.assertTrue(all(empty[k] is None for k in ("POD", "FAR", "CSI")))

    def test_mock_roundtrip_and_corruption(self):
        policy = dict(parameter_sha256="a"*64, threshold=.06)
        h = dict(head=1, methods={"platt": policy})
        spec = dict(method="platt", version="mock", scan_sha256="b"*64, heads=[h])
        lock = dict(freeze_id=export.STUDY, products={"1h_3h": spec})
        lines = [Line("mock", 10, 0, (0,))]
        z = np.zeros(4615, np.float32)
        n = z.astype(int)
        n[0] = 1
        actual = z.copy()
        actual[0] = 2
        events = [[dict(row=0, col=0, cell_id=0, current_ka=-2, event_time=stamp(2006))]]
        with TemporaryDirectory() as tmp, patch.object(verify_issue11, "OUT", Path(tmp)):
            entry = export.save_frame("1h_3h", spec, h, 2006, (z+.06, z+3, z+40), lines,
                                      (n, actual), events, .06, Path(tmp))
            frame, side, audit = verify_issue11.verify_pair(entry, lines, lock, policy)
            self.assertEqual(frame["lightning_points"], [])
            self.assertEqual(frame["line_risks"], [])
            self.assertEqual(side["conditional_count"][0][0], 3)
            self.assertEqual(audit["metrics"]["tp"], 1)
            self.assertEqual(audit["actual_count"][0][0], 1)
            path = Path(tmp) / (entry["stem"] + ".sidecar.json")
            path.write_text(json.dumps({}))
            with self.assertRaises(ValueError):
                verify_issue11.verify_pair(entry, lines, lock, policy)
