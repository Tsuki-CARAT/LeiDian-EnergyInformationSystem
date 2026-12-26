import csv
import json
import numpy as np
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILDER = ROOT / "scripts" / "build_labels.py"
sys.path.insert(0, str(ROOT / "scripts"))
from build_lightning_products import build_product_labels, summarize_label_rates
from taskbook_split import split_summary


class LabelBuilderTests(unittest.TestCase):
    def test_task_book_split_remainder_and_purge_are_explicit(self):
        summary = split_summary()
        self.assertEqual(summary["unassigned_frames"], 14)
        self.assertEqual(summary["leakage_safe_start_counts"],
                         {"train": 1887, "validation": 334, "test": 336})
        self.assertEqual(summary["effective_origin_count"], 2557)
        self.assertEqual(summary["label_only_counts"], {
            "train": 1911,
            "validation": 334,
            "test": 336,
        })

    def test_task_book_head_offsets_and_packed_shape(self):
        counts = np.zeros((2880, 65, 71), dtype=np.uint32)
        counts[0, 0, 0] = 1
        counts[4, 0, 1] = 1
        labels = build_product_labels(counts)
        self.assertEqual(labels["labels_1h_24_packed"].shape, (24, 2784, 577))
        self.assertEqual(labels["labels_3h_8_packed"].shape, (8, 2784, 577))
        self.assertEqual(labels["labels_1h_3h_packed"].shape, (2, 2784, 577))
        head0 = np.unpackbits(labels["labels_1h_24_packed"][0, 0], count=4615, bitorder="little")
        head1 = np.unpackbits(labels["labels_1h_24_packed"][1, 0], count=4615, bitorder="little")
        joint0 = np.unpackbits(labels["labels_1h_3h_packed"][0, 0], count=4615, bitorder="little")
        joint1 = np.unpackbits(labels["labels_1h_3h_packed"][1, 0], count=4615, bitorder="little")
        self.assertEqual((head0[0], head0[1]), (1, 0))
        self.assertEqual(head1[1], 1)
        self.assertEqual(joint0[0], 1)
        self.assertEqual(joint1[1], 1)
        rates = summarize_label_rates(labels)
        self.assertEqual(len(rates["1h_24"]), 24)
        self.assertEqual(len(rates["3h_8"]), 8)
        self.assertEqual(len(rates["1h_3h"]), 2)
        first = rates["1h_24"][0]
        self.assertGreater(first["all_candidate_positive_cell_rate"], 0)
        # Impulses in the warm-up period must not count as training examples.
        train = np.unpackbits(labels["labels_1h_24_packed"][0, 24:1911], axis=1,
                              count=4615, bitorder="little")
        self.assertEqual(first["leakage_safe_split_positive_cell_rate"]["train"], train.mean())

    def test_configured_windows_generate_same_cell_binary_labels(self):
        with tempfile.TemporaryDirectory() as temporary:
            temp = Path(temporary)
            samples = temp / "samples.csv"
            events = temp / "events.csv"
            config = temp / "config.json"
            output = temp / "labels.csv"
            samples.write_text(
                "frame_time,row,col\n2026-06-01T00:00:00Z,1,2\n2026-06-01T00:00:00Z,1,3\n",
                encoding="utf-8",
            )
            events.write_text(
                "event_time,row,col\n2026-06-01T00:30:00Z,1,2\n2026-06-01T01:30:00Z,1,3\n",
                encoding="utf-8",
            )
            config.write_text(json.dumps({
                "products": {
                    "1h_24": {"start_minutes": 0, "end_minutes": 60},
                    "3h_8": {"start_minutes": 0, "end_minutes": 180},
                    "1h_3h": {"start_minutes": 60, "end_minutes": 180},
                }
            }), encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(BUILDER), "--samples", str(samples), "--events", str(events), "--config", str(config), "--output", str(output)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            with output.open("r", encoding="utf-8-sig", newline="") as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(rows[0]["label_1h_24"], "1")
            self.assertEqual(rows[0]["label_3h_8"], "1")
            self.assertEqual(rows[0]["label_1h_3h"], "0")
            self.assertEqual(rows[1]["label_1h_24"], "0")
            self.assertEqual(rows[1]["label_1h_3h"], "1")


if __name__ == "__main__":
    unittest.main()

