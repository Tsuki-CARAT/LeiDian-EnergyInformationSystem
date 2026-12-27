"""Synthetic acceptance cases for red/orange line-hit diagnostics."""

import unittest

import numpy as np

from forecast_check import targets, window
from line_hits import diagnostic, summarize
from line_risk import Line


class LineHitDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.line = Line("MOCK-LINE", 10.0, 0, (71, 71))

    def sample(self, probability, hit):
        prediction = np.zeros((1, 4615), dtype=np.float64)
        prediction[0, 71] = probability
        truth = np.zeros((1, 4615), dtype=bool)
        truth[0, 71] = hit
        return diagnostic(prediction, truth, [self.line])

    def test_red_and_orange_hit_and_miss(self):
        red_hit = self.sample(0.50, True)
        red_miss = self.sample(0.50, False)
        orange_hit = self.sample(0.35, True)
        orange_miss = self.sample(0.35, False)
        self.assertEqual(red_hit["红"], [1, 1])
        self.assertEqual(red_miss["红"], [1, 0])
        self.assertEqual(orange_hit["橙"], [1, 1])
        self.assertEqual(orange_miss["橙"], [1, 0])

    def test_no_alert_is_null_rate(self):
        result = self.sample(0.349, True)
        summary = summarize([result])
        self.assertEqual(summary["红"], dict(alerts=0, hits=0, misses=0, hit_rate=None))
        self.assertEqual(summary["橙"], dict(alerts=0, hits=0, misses=0, hit_rate=None))

    def test_same_cell_towers_and_repeated_strokes_count_once(self):
        prediction = np.zeros((1, 4615), dtype=np.float64)
        prediction[0, 71] = 0.50
        truth = np.zeros((1, 4615), dtype=bool)
        truth[0, 71] = True
        per_line = {self.line.name: {"红": [0, 0], "橙": [0, 0]}}
        result = diagnostic(prediction, truth, [self.line], per_line)
        summary = summarize([result])
        self.assertEqual(result["红"], [1, 1])
        self.assertEqual(summary["红"]["alerts"], 1)
        self.assertEqual(summary["红"]["hits"], 1)
        self.assertEqual(per_line[self.line.name]["红"], [1, 1])

    def test_window_is_left_closed_right_open(self):
        counts = np.zeros((5, 4615), dtype=np.int32)
        peaks = np.zeros_like(counts, dtype=np.float32)
        counts[0, 71], counts[3, 71], counts[4, 71] = 2, 1, 9
        peaks[0, 71], peaks[3, 71], peaks[4, 71] = 5, 7, 80
        offsets = window("1h_24", 1)
        actual_count, actual_peak = targets(counts, peaks, 1, offsets)
        self.assertEqual(offsets, (0, 4))
        self.assertEqual(actual_count[0, 71], 3)
        self.assertEqual(actual_peak[0, 71], 7)
        self.assertEqual(bool(actual_count[0, 71]), True)


if __name__ == "__main__":
    unittest.main()
