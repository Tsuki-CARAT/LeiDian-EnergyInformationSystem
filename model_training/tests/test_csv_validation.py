import argparse
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_csv import check_foreign_key, export_frame, profile_csv


class CsvValidationTests(unittest.TestCase):
    def test_foreign_key_can_be_scoped_to_in_grid_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent = root / "grid.csv"
            local = root / "points.csv"
            parent.write_text("cell_id\n1\n2\n", encoding="utf-8")
            local.write_text("in_grid,cell_id\n1,1\n0,9000\n1,2\n", encoding="utf-8")
            result = check_foreign_key(local, "cell_id=grid.csv:cell_id", "in_grid=1")
            self.assertTrue(result["ok"])
            self.assertEqual(result["checked_non_empty_values"], 2)

    def test_profile_reports_missing_values_and_duplicate_key_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "rows.csv"
            path.write_text(
                "frame_time,cell_id,value\n2025-06-01T00:00:00Z,1,0.1\n2025-06-01T00:15:00Z,1,\n",
                encoding="utf-8",
            )
            report = profile_csv(path, "frame_time", ["cell_id"])
            self.assertEqual(report["rows"], 2)
            self.assertEqual(report["fields"]["value"]["missing"], 1)
            self.assertEqual(report["duplicate_primary_key_rows"], 1)
            self.assertEqual(report["time_min"], "2025-06-01T00:00:00+00:00")

    def test_exporter_requires_complete_65_by_71_grid(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "frame.csv"
            output = root / "frame.json"
            with source.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["frame_time", "row", "col", "cell_id", "probability"])
                for row in range(65):
                    for col in range(71):
                        writer.writerow(["2025-06-01T00:00:00Z", row, col, row * 71 + col, 0.25])
            args = argparse.Namespace(
                timestamp_column="frame_time",
                row_column="row",
                col_column="col",
                value_column="probability",
                frame_time="2025-06-01T00:00:00Z",
                frame_output=str(output),
                product="1h_24",
                path=str(source),
                cell_id_column="cell_id",
            )
            result = export_frame(args)
            self.assertEqual(result["shape"], [65, 71])
            frame = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(len(frame["probability_grid"]), 65)
            self.assertEqual(len(frame["probability_grid"][0]), 71)
            self.assertFalse(frame["is_mock"])


if __name__ == "__main__":
    unittest.main()

