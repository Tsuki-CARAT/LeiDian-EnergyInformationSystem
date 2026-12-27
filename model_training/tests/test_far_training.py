import sys
from pathlib import Path
import unittest

import torch
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from train_far import history, split_events, spatial_cost, Correction
from train_far_history import features, Adjust
from train_far_short import contrast
from far_metrics import equal_hits
from far_resolution import grid
from score_far import select


class FarTrainingTest(unittest.TestCase):
    def test_no_lookahead_in_contrast(self):
        f = torch.zeros(2,57,8,8)
        f[:,25:28] = 1
        self.assertEqual(contrast(f,"trend").abs().sum(),0)
        f[:,27] += 1
        self.assertEqual(contrast(f,"trend")[:,1].min(),1)
        self.assertEqual(contrast(f,"polarity").abs().sum(),0)

    def test_operating_points(self):
        p = np.array([.001,.001,.002,.003,.004], np.float32)
        y = np.array([True, True, True, False, True])
        self.assertIsNone(equal_hits(p,y,3))
        self.assertEqual(equal_hits(p,y,2)["fp"],1)
        best, matched = grid(p,y,3)
        self.assertEqual(matched["threshold"],.001)
        self.assertEqual(best["tp"],4)
        self.assertIsNone(grid(p*0,y,1)[1])

    def test_cross_period_gate(self):
        a = dict(best_CSI=.05,best_FAR=.94,best_fp=80,transfer_FAR=.94,
                 transfer_POD=.4,transfer_CSI=.05)
        b = dict(a,strict_FAR=.93,strict_fp=70)
        pair = dict(parent=a,new=b)
        self.assertEqual(select([pair,pair])["choice"],"new")
        changed = dict(parent=a,new=dict(b,transfer_POD=.39))
        self.assertEqual(select([pair,changed])["choice"],"parent")

    def test_edges(self):
        rows = [dict(time="2026-06-01 00:"+time, cell_id=73, row=1, col=2,
                     in_grid=1, current_ka=1 if i==1 else -1)
                for i,time in enumerate(("04:59.999","05:00","14:59","15:00","30:00"))]
        arr = split_events(rows,2)
        np.testing.assert_array_equal(arr[:,:,1,2], [[1,1,1,1],[1,0,0,0]])
        with self.assertRaises(ValueError):
            split_events([dict(rows[0],cell_id=99)], 2)

    def test_future_independence(self):
        ids = torch.tensor([20])
        x = torch.rand(22,4,8,8)
        x[:,3] = 0
        for fn in [lambda v: history(v,ids,False),lambda v: history(v,ids,True),
                   lambda v: features(v[:,0],ids)]:
            y = fn(x)
            alt = x.clone()
            alt[20:] = 0
            torch.testing.assert_close(fn(alt),y,rtol=0,atol=0)
        self.assertEqual(history(x,ids,False).size(1),32)

    def test_zero_and_gradient(self):
        z = torch.randn(3,2,4,4,requires_grad=True)
        y = torch.zeros_like(z)
        self.assertEqual(spatial_cost(z,y).item(),0)
        y[0,1,1,1] = 1
        spatial_cost(z,y).backward()
        self.assertLess(z.grad[0,1,1,1].item(),0)
        self.assertEqual(z.grad[1:].abs().sum().item(),0)
        for net,n in ((Correction(2),57),(Adjust(2,False),12),(Adjust(2,True),12)):
            out = net(torch.randn(3,n,4,4),z.detach())
            torch.testing.assert_close(out,z.detach())

    def test_exact_origin_order(self):
        counts = torch.zeros(300,2,2)
        counts[0] = 1
        counts[298] = 1
        data = features(counts,torch.tensor([1,298,299]))
        self.assertGreater(data[0].min().item(),0)
        self.assertEqual(data[1].abs().sum().item(),0)
        self.assertGreater(data[2].min().item(),0)
