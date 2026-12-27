import sys
import unittest
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from train_followup import batch_order, snapshots, snapshot, TRAIN, BATCH
from score_followup import undo_weight, strict_point, compare
from audit_followup import at_hits


class FollowupTests(unittest.TestCase):
    def test_same_hits_keeps_ties_and_rejects_unreachable(self):
        pos = np.array([.1, .2, .2, .4])
        neg = np.array([.1, .2, .3])
        row = at_hits(pos, neg, 2)
        self.assertEqual((row["tp"], row["fp"], row["threshold"]), (3, 2, .2))
        for k in (0, len(pos)+1):
            with self.assertRaises(ValueError):
                at_hits(pos, neg, k)

    def test_coverage_and_spacing(self):
        n = TRAIN[1]-TRAIN[0]
        order = batch_order(n, True)
        self.assertEqual(len(order.split(BATCH)), 118)
        self.assertTrue(torch.equal(order.sort().values, torch.arange(n)))
        for batch in order.split(BATCH):
            self.assertTrue(torch.all(batch.diff() == 118))

    def test_causal_gather_and_masks(self):
        x = torch.arange(250*25).view(250, 25, 1, 1).float()
        ids = torch.tensor([0, 1, 118, 236])
        for variant in ("no_met", "combo"):
            got = snapshots(x, ids, variant)
            expected = torch.cat([snapshot(x, variant, TRAIN[0]+i, TRAIN[0]+i+1) for i in ids.tolist()])
            self.assertTrue(torch.equal(got, expected))
            x[237:] = -99
            self.assertTrue(torch.equal(got, snapshots(x, ids, variant)))

    def test_inverse_weight_preserves_ranking(self):
        p = np.linspace(0, 1, 101)
        weighted = 5*p/(1+4*p)
        corrected = undo_weight(weighted, 5)
        np.testing.assert_allclose(corrected, p, atol=1e-7)
        self.assertTrue((np.diff(corrected) > 0).all())
        with self.assertRaises(ValueError):
            undo_weight(p, 0)

    def test_extra_floor(self):
        h = dict(positives=10, n=100)
        table = [(8, 20), (5, 1), (5, 1)]
        self.assertEqual(strict_point(table, h, 5)["threshold"], .02)
        self.assertEqual(strict_point(table, h, 8)["threshold"], .01)
        self.assertIsNone(strict_point(table, h, 9))

    def test_improvement_over_ref_alone_is_insufficient(self):
        def score(p):
            return dict(heads=2, feasible=2, matched_precision=p, best_CSI=.05, seconds=10)
        seed = dict(ref=score(.01), pr=score(.03), long=score(.02), spread=score(.01), both=score(.03))
        self.assertEqual(compare([seed, seed])["candidate"], "pr")
        self.assertEqual(compare([seed, dict(seed, both=score(.04))])["candidate"], "both")
