"""Mock-only checks for §3. No course data or training outputs needed."""

import json
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import etl_parquet_duckdb as etl
from m2_store import partition_path, rebuild_day, verify_splits
from m2_workloads import DAY, WINDOW, Windows, compare, dense, sql_grid
from taskbook_split import split_summary
from training_features import make_masks


class MockWindows(unittest.TestCase):
    def test_same_instant_and_exact_boundary(self):
        stream = Windows()
        stream.ingest([(DAY, 71, 10), (DAY, 71, -20), (DAY + WINDOW, 71, -7)])
        self.assertEqual(stream.watermark, DAY)
        self.assertEqual(stream.accepted, 3)
        self.assertEqual(stream.final[0].sum(), 0)
        stream.advance(DAY + 2 * WINDOW)
        self.assertEqual(stream.final[0][:2, 71].tolist(), [2, 1])
        self.assertEqual(stream.final[1][:2, 71].tolist(), [20, 7])

    def test_watermark_rejects_closed_only(self):
        stream = Windows()
        stream.ingest([(DAY + 2 * WINDOW, 0, -1)])
        self.assertEqual(stream.watermark, DAY + WINDOW)
        stream.ingest([(DAY + WINDOW - timedelta(microseconds=1), 0, 50)])
        stream.ingest([(DAY + WINDOW, 0, 20)])
        self.assertEqual(stream.dropped, 1)
        self.assertEqual(stream.accepted, 2)
        self.assertEqual(stream.watermark, DAY + WINDOW)
        stream.advance(DAY + timedelta(days=1))
        self.assertEqual(stream.final[1][:3, 0].tolist(), [0, 20, 1])
        self.assertFalse(stream.active)

    def test_invalid_batches(self):
        for batch in (
            [],
            [(DAY, 4615, 0)],
            [(DAY, 0, float("nan"))],
            [(DAY + timedelta(days=1), 0, 1)],
        ):
            with self.assertRaises(ValueError):
                Windows().ingest(batch)


class MockEtl(unittest.TestCase):
    def test_grid_inclusion_and_time(self):
        with duckdb.connect() as db:
            db.execute("""CREATE VIEW points AS SELECT * FROM (VALUES
                (TIMESTAMP '2026-06-01 00:14:59.999', 71, -3, 1),
                (TIMESTAMP '2026-06-01 00:14:59.999', 71, 2, 1),
                (TIMESTAMP '2026-06-01 00:15:00', 71, 8, 1),
                (TIMESTAMP '2026-06-01 00:15:00', -1, 100, 0)
                ) v(time,cell_id,current_ka,in_grid)""")
            n, peak = sql_grid(db)
            self.assertEqual(int(n.sum()), 3)
            self.assertEqual(n[:2, 71].tolist(), [2, 1])
            self.assertEqual(peak[:2, 71].tolist(), [3, 8])
            self.assertEqual(sql_grid(db, minutes=30)[0][0, 71], 3)

    def test_invalid_bounds(self):
        for slot, cell in [(-1, 0), (2880, 0), (0, 4615), (0, -1)]:
            with self.assertRaises(ValueError):
                dense([slot], [cell], [1], [1])

    def test_amplification_does_not_scale_peak(self):
        n = np.zeros((1, 4615), dtype=np.uint32)
        n[0, 71] = 1
        peak = n * 3
        compare((n * 10, peak), (n, peak), 10)
        for wrong in [(n, peak), (n * 10, peak * 10), (np.roll(n * 10, 1), peak)]:
            with self.assertRaisesRegex(ValueError, "逐格对账失败"):
                compare(wrong, (n, peak), 10)

    def test_daily_replay(self):
        table = pa.table({"time": [DAY, DAY, DAY + timedelta(days=1)], "n": [1, 2, 3]})
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = "2026-06-15", "2026-06-16"
            rebuild_day(table, b, root)
            backup = partition_path(root, b).read_bytes()
            for _ in range(2):
                self.assertEqual(rebuild_day(table, a, root), 2)
            self.assertEqual(partition_path(root, b).read_bytes(), backup)
            self.assertEqual(
                pq.ParquetFile(partition_path(root, a)).read()["n"].to_pylist(), [1, 2]
            )
            with self.assertRaises(ValueError):
                rebuild_day(table, "2026-06-17", root)
            with self.assertRaises(ValueError):
                rebuild_day(table, "2026-07-01", root)

    def test_cutoff_failure(self):
        masks = make_masks()
        verify_splits(masks, split_summary())
        masks["train"][1911] = True
        with self.assertRaises(ValueError):
            verify_splits(masks, split_summary())

    def test_failure_does_not_publish_success(self):
        with TemporaryDirectory() as tmp, patch.object(etl, "LOCAL", Path(tmp)):
            report = {"gates": {"G2": {"on_failure": "停止"}, "G3": {"status": "未执行"}}}
            with self.assertRaisesRegex(ValueError, "G2 失败"):
                etl.gate(report, "G2", lambda: int("mock"))
            result = json.loads((Path(tmp) / "last_failure.json").read_text(encoding="utf8"))
            self.assertEqual(result["gates"]["G2"]["status"], "失败")
            self.assertEqual(result["gates"]["G3"]["status"], "未执行")
