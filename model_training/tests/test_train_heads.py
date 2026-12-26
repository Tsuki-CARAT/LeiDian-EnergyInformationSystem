import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from train_heads import binary_metrics, choose_validation_threshold


class HeadTrainingTests(unittest.TestCase):
    def test_confusion_metrics_match_hand_calculation(self):
        y = np.array([1, 1, 0, 0], dtype=np.uint8)
        probability = np.array([0.9, 0.4, 0.8, 0.1], dtype=np.float32)
        report = binary_metrics(y, probability, 0.5)
        self.assertEqual((report["tp"], report["fp"], report["fn"], report["tn"]), (1, 1, 1, 1))
        self.assertAlmostEqual(report["CSI"], 1 / 3)
        self.assertAlmostEqual(report["POD"], 0.5)
        self.assertAlmostEqual(report["FAR"], 0.5)
        self.assertAlmostEqual(report["HSS"], 0.0)

    def test_threshold_is_selected_from_validation_csi(self):
        y = np.array([1, 1, 0, 0], dtype=np.uint8)
        probability = np.array([0.9, 0.4, 0.8, 0.1], dtype=np.float32)
        threshold, metrics = choose_validation_threshold(y, probability)
        self.assertAlmostEqual(threshold, 0.11)
        self.assertAlmostEqual(metrics["CSI"], 2 / 3)


if __name__ == "__main__":
    unittest.main()
