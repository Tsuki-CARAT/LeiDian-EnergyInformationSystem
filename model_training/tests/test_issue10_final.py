import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from tempfile import TemporaryDirectory

import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import issue10_final as final
from issue10_freeze import immutable, validate_scan, fingerprint
from precision_metrics import scan, points


class TestFixedScoring(unittest.TestCase):
    def test_effective_origins(self):
        mask = np.zeros(2784, bool)
        mask[2435:2771] = True
        self.assertEqual(final.checked_split("test",mask),(2435,2771))
        mask[2771] = True
        with self.assertRaises(ValueError):
            final.checked_split("test",mask)

    def test_labels_are_half_open(self):
        counts = np.zeros((12,65,71),np.uint32)
        counts[3,1,0] = counts[4,1,1] = 1
        expected = np.zeros((1,4615),np.uint8)
        expected[0,71] = 1
        packed = np.packbits(expected,axis=-1,bitorder="little")
        actual = final.truth_for_head(packed,counts,0,1,(0,4))
        np.testing.assert_array_equal(actual,expected)
        with self.assertRaises(ValueError):
            final.truth_for_head(packed,counts,0,1,(0,12))

    def test_no_threshold_search_or_refit(self):
        p = np.array([.1,.2,.3,.4,.5,.6,.7,.8],np.float32)
        y = np.array([0,0,1,0,1,0,1,1],bool)
        cfg = dict(threshold=.5,params=[1.,0.])
        with patch("issue10_calibration.fit_all",side_effect=AssertionError), \
             patch("issue10_calibration.scan",side_effect=AssertionError), \
             patch("precision_metrics.scan",side_effect=AssertionError):
            r = final.operating_point(p,y,"raw",cfg,.5)
            flipped = final.operating_point(p,~y,"raw",cfg,.5)
        self.assertEqual(r["point"]["threshold"],flipped["point"]["threshold"])
        self.assertEqual(r["point"]["alerts"],flipped["point"]["alerts"])
        for k,v in dict(tp=3,fp=1,fn=1,tn=3,CSI=.6,POD=.75,FAR=.25,precision=.75,HSS=.5).items():
            self.assertEqual(r["point"][k],v)
        self.assertAlmostEqual(r["brier"],float(np.mean((p.astype(float)-y)**2)))

    def test_undefined_and_bins(self):
        p = np.array([.0,.1,.2,.2],np.float32)
        empty = final.operating_point(p,np.zeros(4,bool),"raw",dict(params=[1,0],threshold=.5),0)
        for k in ("precision","POD","FAR","HSS","CSI"):
            self.assertIsNone(empty["point"][k])
        self.assertIsNone(empty["ap"])
        self.assertEqual([r["n"] for r in empty["bins"]][:3],[1,1,2])

    def test_wrong_scan_and_tie(self):
        table,_ = scan(np.array([True,False]),np.array([.5,.5]))
        pick = points(table)[0]
        validate_scan(table,pick)
        self.assertEqual(pick["threshold"],.01)
        with self.assertRaises(ValueError):
            validate_scan(table,table[1])
        with self.assertRaises(ValueError):
            validate_scan(table[:-1],pick)

    def test_immutable_output(self):
        with TemporaryDirectory() as tmp:
            f = Path(tmp)/"artifact.json"
            immutable(f,b"abc\n")
            immutable(f,b"abc\n")
            with self.assertRaises(ValueError):
                immutable(f,b"bad")
            self.assertEqual(f.read_bytes(),b"abc\n")
        self.assertNotEqual(fingerprint({"k":.2}),fingerprint({"k":.21}))

    def test_pinned_freeze(self):
        lock = final.base.read(final.base.ROOT/"experiments/issue10/frozen/manifest.json")
        self.assertEqual(lock.pop("freeze_id"),final.STUDY)
        self.assertEqual(fingerprint(lock),final.STUDY)
        self.assertEqual(sum(len(x["heads"]) for x in lock["products"].values()),34)
        self.assertTrue(all(set(h["methods"])==set(final.METHODS)
                            for line in lock["products"].values() for h in line["heads"]))
