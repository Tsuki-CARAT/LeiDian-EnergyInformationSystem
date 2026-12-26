import unittest
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from motion_probe import translate, fields, displacement, residual
from validation_calibration import fit, calibrate, quality, scan, FIRST, LATER, reverse_check


class ValidationMotionTests(unittest.TestCase):
    def test_direction_and_edge(self):
        a = torch.zeros(1,19,19)
        a[0,6:10,6:10] = 1
        delta = torch.tensor([[2,-3]])
        b = translate(a,delta)
        self.assertTrue(torch.equal(displacement(a,b),delta))
        self.assertTrue(torch.equal(displacement(a,a*0),delta*0))
        self.assertEqual(float(translate(a,delta*6).sum()),0.)

    def test_motion_is_causal(self):
        c = torch.zeros(8,19,19)
        c[1,3:7,3:7] = 1
        c[3,4:8,5:9] = 1
        original,d = fields(c,torch.tensor([4]))
        c[4:] = 2
        torch.testing.assert_close(original,fields(c,torch.tensor([4]))[0])
        self.assertEqual(d.tolist(),[[1,2]])
        self.assertFalse(torch.equal(original[:,0],original[:,1]))
        self.assertEqual(float(residual(original[:,1],torch.zeros(2,3)).abs().max()),0.)

    def test_positive_slope_and_inverse(self):
        p = np.linspace(.01,.99,200,dtype=np.float32)
        y = (np.arange(200)%7==0)
        methods = fit(p,y,3)
        for a,b in methods.values():
            self.assertGreater(a,0)
            q = calibrate(p,[a,b])
            self.assertTrue(np.all(np.diff(q)>=0))
        np.testing.assert_allclose(calibrate(p,methods["inverse"]),p/(p+3*(1-p)),rtol=2e-6)
        with self.assertRaises(ValueError):
            fit(p,np.zeros_like(y),3)

    def test_transfer_bins_and_gap(self):
        p = np.array([[0,.05,.1,.2,.5,.9,1]],np.float32)
        y = p>.2
        self.assertGreaterEqual(LATER-FIRST+1,96)
        self.assertEqual(quality(p,y),scan(y,p)[1])
        lo,hi = reverse_check(p)["alerts"]
        self.assertGreater(lo,hi)
