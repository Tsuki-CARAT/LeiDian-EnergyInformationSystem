import sys
import unittest
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from train_storm import causal_prior, frame_weights, forward, objective, base
from score_storm import common_floor, verdict, select


class StormTests(unittest.TestCase):
    def test_prefix_and_cutoff(self):
        counts = np.arange(72).reshape(12, 2, 3)%3
        bias = causal_prior(counts, 8)
        self.assertEqual(bias.shape, (9, 1, 2, 3))
        self.assertTrue((bias[0] == 0).all())
        counts[4:] = 0
        changed = causal_prior(counts, 8)
        np.testing.assert_array_equal(changed[:5], bias[:5])
        self.assertFalse(np.array_equal(changed[-1], bias[-1]))
        counts[8:] = 30
        np.testing.assert_array_equal(changed, causal_prior(counts, 8))

    def test_per_active_frame(self):
        counts = np.array([[[0,0]], [[1,4]], [[7,0]]])
        bias = causal_prior(counts, 3)
        np.testing.assert_allclose(np.exp(bias[-1, 0, 0]), [203/202,201/202], rtol=1e-6)
        np.testing.assert_array_equal(bias, causal_prior(counts>0, 3))
        with self.assertRaises(ValueError):
            causal_prior(counts, 4)

    def test_balance_by_head(self):
        y = torch.zeros(3, 2, 8, 8)
        y[1, 0] = 1
        y[2, 1, :4] = 1
        w = frame_weights(y)
        torch.testing.assert_close(w.mean(0), torch.ones(2))
        self.assertLess(w[1, 0], w[0, 0])
        self.assertEqual(w[0, 1], w[1, 1])

    def test_loss_identity(self):
        y = torch.ones(5, 3, 2, 4, 4)
        y[2:, 0, 1] = 0
        outputs = (*torch.randn(3, 5, 2, 4, 4).unbind(), None, torch.tensor(2.))
        pos = torch.tensor([3., 4.])
        torch.testing.assert_close(objective(outputs, y, pos, torch.ones(5, 2)),
                                   base.objective(outputs, y, pos))

    def test_bias_keeps_other_tasks(self):
        x = torch.zeros(2, 3, 2, 2)
        bias = torch.ones(1, 2, 2)
        out = forward(lambda v:(v, v, v, None, None), x, bias)
        torch.testing.assert_close(out[0], x+1)
        torch.testing.assert_close(out[1], x)
        self.assertEqual(out[0].shape, x.shape)

    def test_paired_gate(self):
        def row(p, fp, valid=2):
            return dict(heads=2, feasible=2, strict_feasible=valid, strict_fp=fp,
                        matched_precision=p, best_CSI=.03)
        ref = [row(.04, 200), row(.05, 100)]
        self.assertEqual(common_floor({"matched":{"tp":4}}, {"matched":{"tp":8}}), 8)
        worse = [row(.06, 100), row(.07, 101)]
        self.assertNotEqual(verdict(worse, ref, ref), "达标")
        self.assertNotEqual(verdict([row(.06, 100, 1)]*2, ref, ref), "达标")
        pairs = dict(pr=ref, previous=ref, prior=worse, balance=[row(.06, 95)]*2,
                     joint=[row(.055, 80)]*2)
        self.assertEqual(select(pairs)["selected"], "joint")
