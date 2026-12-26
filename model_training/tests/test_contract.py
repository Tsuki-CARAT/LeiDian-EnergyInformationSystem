import json
import sys
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from lei_dian_contract import GRID_COLS, GRID_ROWS, cell_id, make_frame, validate_frame_time
from train_baseline import chronological_split, fit_logistic, fit_scaler, sigmoid, transform


class ContractTests(unittest.TestCase):
    def test_mock_frame_and_events_are_in_june_2026(self):
        frame = json.loads((ROOT / "mock" / "probability_frame.mock.json").read_text(encoding="utf-8"))
        self.assertTrue(frame["lightning_points"])
        times = [validate_frame_time(frame["frame_time"])]
        times.extend(point["event_time"] for point in frame["lightning_points"])
        for value in times:
            with self.subTest(timestamp=value):
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
                self.assertEqual((dt.year, dt.month), (2026, 6))

    def test_bottom_left_origin_and_south_to_north_row_order(self):
        mock = json.loads((ROOT / "mock" / "probability_frame.mock.json").read_text(encoding="utf-8"))
        schema = json.loads((ROOT / "schemas" / "probability_frame.schema.json").read_text(encoding="utf-8"))
        grid = [[0.0] * GRID_COLS for _ in range(GRID_ROWS)]
        grid[0][0], grid[64][0] = 0.1, 0.9
        frame = make_frame(mock["frame_time"], mock["product"], grid, mock=True)
        expected = "bottom_left_zero_based"
        self.assertEqual(frame["grid"]["coordinate_origin"], expected)
        self.assertEqual(mock["grid"]["coordinate_origin"], expected)
        grid_schema = schema["properties"]["grid"]
        self.assertIn("coordinate_origin", grid_schema["required"])
        self.assertEqual(grid_schema["properties"]["coordinate_origin"]["const"], expected)
        self.assertEqual(frame["probability_grid"][0][0], 0.1)
        self.assertEqual(frame["probability_grid"][64][0], 0.9)

    def test_cell_id_is_row_major_and_bounds_checked(self):
        self.assertEqual(cell_id(0, 0), 0)
        self.assertEqual(cell_id(64, 70), 4614)
        with self.assertRaises(ValueError):
            cell_id(65, 0)

    def test_time_must_align_to_15_minutes(self):
        self.assertEqual(validate_frame_time("2026-06-01T00:15:00Z"), "2026-06-01T00:15:00Z")
        with self.assertRaises(ValueError):
            validate_frame_time("2026-06-01T00:07:00Z")
        with self.assertRaises(ValueError):
            validate_frame_time("2026-06-01T00:15:00")

    def test_mock_sample_has_full_probability_shape(self):
        path = ROOT / "mock" / "probability_frame.mock.json"
        frame = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(frame["is_mock"])
        self.assertEqual(frame["grid"]["rows"], GRID_ROWS)
        self.assertEqual(frame["grid"]["cols"], GRID_COLS)
        self.assertEqual(len(frame["probability_grid"]), GRID_ROWS)
        self.assertTrue(all(len(row) == GRID_COLS for row in frame["probability_grid"]))
        self.assertTrue(all(0 <= p <= 1 for row in frame["probability_grid"] for p in row))

    def test_make_frame_rejects_wrong_grid_shape(self):
        with self.assertRaises(ValueError):
            make_frame("2026-06-01T00:00:00Z", "1h_24", [[0.0]])

    def test_logistic_baseline_outputs_finite_probabilities(self):
        x = [[-2.0], [-1.0], [1.0], [2.0]]
        means, scales = fit_scaler(x)
        scaled = transform(x, means, scales)
        weights = fit_logistic(scaled, [0, 0, 1, 1], seed=7, epochs=50)
        self.assertTrue(all(0 <= sigmoid(weights[0] + weights[1] * row[0]) <= 1 for row in scaled))

    def test_chronological_split_keeps_same_timestamp_together(self):
        rows = []
        for hour in range(20):
            timestamp = f"2026-06-01T{hour:02d}:00:00Z"
            rows.extend([{"frame_time": timestamp, "row": 0}, {"frame_time": timestamp, "row": 1}])
        splits = chronological_split(rows, "frame_time")
        timestamp_sets = [{row["frame_time"] for row in part} for part in splits.values()]
        self.assertFalse(timestamp_sets[0] & timestamp_sets[1])
        self.assertFalse(timestamp_sets[0] & timestamp_sets[2])
        self.assertFalse(timestamp_sets[1] & timestamp_sets[2])
        self.assertTrue(all(len(part) % 2 == 0 for part in splits.values()))


if __name__ == "__main__":
    unittest.main()

