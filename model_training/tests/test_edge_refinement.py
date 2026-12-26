import sys
import unittest
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from train_edge import Decoder, CASES, observed, hard_mask, loss
from score_edge import ranking, select
from train_edge_joint import approx_ap, Joint, joint_loss


class EdgeTests(unittest.TestCase):
    def test_earliest_origin_and_future_perturbation(self):
        frames = torch.arange(36).view(36,1,1).float().expand(36,9,11).clone()
        a = observed(frames,torch.tensor([24]),True)
        self.assertEqual(a.shape,(1,32,9,11))
        self.assertEqual(float(a[0,-1,0,0]),0.)
        frames[24:] = 1000
        torch.testing.assert_close(a,observed(frames,torch.tensor([24]),True))
        torch.testing.assert_close(a[:,:12],observed(frames,torch.tensor([24])))

    def test_weight_excludes_positives(self):
        y = torch.zeros(2,2,9,11)
        y[0,0,0,0]=1
        z = torch.full_like(y,-5)
        z[1,0,5,5]=2.
        obs = torch.zeros(2,12,9,11)
        obs[1,8,-1,-1]=1.
        mask = hard_mask(y,z,obs)
        self.assertFalse(mask[0,0,0,0])
        self.assertEqual(int(mask[0,0].sum()),8)
        self.assertFalse(bool(mask[0,1].any()))
        self.assertTrue(mask[1,0,5,5])
        self.assertFalse(mask[1,1,5,5])
        self.assertTrue(bool(mask[1,:,-1,-1].all()))

    def test_exact_loss_multipliers(self):
        y = torch.tensor([[[[0.,1.,0.]]]])
        z = torch.zeros_like(y)
        mask = torch.tensor([[[[True,False,False]]]])
        for case,w in (("point",1.),("hard15",1.5),("hard20",2.),("hard30",3.)):
            value = loss(z,y,torch.tensor([4.]),torch.ones(1,1),case,mask)
            self.assertAlmostEqual(float(value),np.log(2)*(5+w)/3,places=6)

    def test_zero_start_and_odd_shapes(self):
        for case in CASES:
            net = Decoder(2,case)
            out = net(torch.randn(1,48 if case=="history" else 28,13,15))
            self.assertEqual(out.shape,(1,2,13,15))
            self.assertEqual(int(out.count_nonzero()),0)

    def test_ap_and_thresholds_when_tied(self):
        pos,neg = np.array([.5,.9]),np.array([.2,.5])
        s = ranking(pos,neg)
        self.assertAlmostEqual(s["ap"],(1+2/3)/2)
        z = torch.tensor([[[[.9,.5,.5,.2]]]])
        y = torch.tensor([[[[1.,1.,0.,0.]]]])
        self.assertAlmostEqual(float(approx_ap(z,y)),s["ap"])
        self.assertEqual(s["pod90"],1.)
        self.assertTrue(s["target"])
        self.assertFalse(ranking(np.array([.1]),np.ones(30))["target"])

    def test_selection_enforces_both_seeds(self):
        def row(fp,p):
            return dict(heads=2,feasible=2,matched_precision=p,best_CSI=.07,strict_fp=fp)
        parent = [row(100,.09)]*2
        bad = [row(40,.11),row(101,.12)]
        good = [row(98,.10)]*2
        self.assertEqual(select(dict(parent=parent,bad=bad))["selected"],"parent")
        self.assertEqual(select(dict(parent=parent,bad=bad,good=good))["selected"],"good")

    def test_joint_backpropagates_and_removes_hook(self):
        net = Joint("1h_3h")
        x = torch.randn(1,4,25,65,71)
        obs = torch.randn(1,12,65,71)
        out = net(x,obs)
        orig = net.backbone(x)
        torch.testing.assert_close(out[0],orig[0])
        y = torch.zeros(1,3,2,65,71)
        y[0,0,0,0,0]=1.
        joint_loss(out,y,torch.ones(2),torch.ones(1,1),obs,"boundary").backward()
        self.assertTrue(bool(net.detail.readout.weight.grad.abs().sum()>0))
        self.assertTrue(bool(net.backbone.decoder[-1].weight.grad.abs().sum()>0))
        self.assertEqual(len(net.backbone.decoder[-1]._forward_pre_hooks),0)
