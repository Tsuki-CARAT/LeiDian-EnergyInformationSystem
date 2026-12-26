import io
import sys
import unittest
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
import train_precision as train
from score_precision import previous, labels
from precision_metrics import scan, points, pick, summarize, metrics


class PrecisionTests(unittest.TestCase):
    def test_threshold_and_bin_equality(self):
        y = np.array([1, 0, 0, 1, 0, 1])
        p = np.array([0, .01, .09, .1, .99, 1], np.float32)
        table, q = scan(y, p)
        for i, entry in enumerate(table, 1):
            pred = p >= np.float32(i/100)
            self.assertEqual(entry["tp"], (pred & (y == 1)).sum())
            self.assertEqual(entry["fp"], (pred & (y == 0)).sum())
            self.assertEqual(sum(entry[k] for k in ("tp","fp","fn","tn")), len(y))
        self.assertEqual([b["n"] for b in q["bins"]], [3,1,0,0,0,0,0,0,0,2])
        self.assertIsNone(q["bins"][2]["mean"])

    def test_no_alarm_or_insufficient_pod(self):
        table, _ = scan([1, 0], [0, 0])
        best, m, reason = points(table, 1)
        self.assertIsNone(best["precision"])
        self.assertIsNone(best["FAR"])
        self.assertEqual(best["threshold"], .01)
        self.assertIsNone(m)
        self.assertTrue(reason)
        table, _ = scan([1, 0], [.001, .4])
        self.assertIsNone(points(table, 1)[1])
        table, _ = scan([0, 0], [.8, .1])
        self.assertIsNone(points(table)[1])

    def test_pod_floor_ties_reselect_baseline(self):
        low = metrics(4, 2, 2, 92, .1)
        high = metrics(2, 1, 4, 93, .2)
        precise = metrics(1, 0, 5, 94, .3)
        self.assertEqual(points([high, low, precise], 2)[1], low)
        self.assertEqual(points([high, low, precise], 1)[1], precise)
        earlier = dict(low, threshold=.03)
        self.assertEqual(points([low, earlier])[1], earlier)

    def test_missing_head_or_one_bad_seed_blocks_replacement(self):
        def one(p, n=2):
            return dict(feasible=n, heads=2, matched_precision=p, best_CSI=.2, seconds=10)
        data = {"ref": [one(.1), one(.1)], "a": [one(.2), one(.09)],
                "b": [one(.2), one(.3, 1)]}
        self.assertEqual(pick(data)[0], "ref")
        data["c"] = [one(.1), one(.11)]
        self.assertEqual(pick(data)[0], "c")
        data["c"][1]["best_CSI"] = .19
        self.assertEqual(pick(data)[0], "ref")

    def test_causal_windows_and_masks(self):
        x = torch.arange(40*25, dtype=torch.float32).view(40, 25, 1, 1)
        h = train.snapshot(x, "hist8", 24, 25)
        self.assertEqual(h.shape[1], 8)
        self.assertTrue((h == x[0]).all())
        origin = 40
        prior = train.snapshot(x, "hist8", origin, origin+1)
        x[origin-24+1:] = 1000
        torch.testing.assert_close(prior, train.snapshot(x, "hist8", origin, origin+1))
        for code, columns in train.MASKS.items():
            base = train.snapshot(x, "ref", 26, 28)
            mask = train.snapshot(x, code, 26, 28)
            base[:, :, columns] = 0
            torch.testing.assert_close(mask, base)
        counts = np.zeros((40, 2))
        counts[[8, 19, 20], [0, 1, 0]] = 1
        np.testing.assert_array_equal(previous(counts,20,4), [False,True])
        np.testing.assert_array_equal(previous(counts,20,12), [True,True])
        counts[20:] = 999
        np.testing.assert_array_equal(previous(counts,20,4), [False,True])

    def test_no_test_rows(self):
        class Guard:
            def __getitem__(self, sl):
                if sl[1].stop > 2340:
                    raise AssertionError("test access")
                return np.zeros((2, sl[1].stop-sl[1].start, 577), np.uint8)
        r, y = labels({"labels_1h_3h_packed": Guard()}, "1h_3h")
        self.assertEqual(y.shape, (2,334,4615))
        self.assertLess(train.VAL[1]-1+95, 2435)

    def test_sampling_loss_and_early_stopping(self):
        self.assertFalse(train.stopping([.5,.4,.4,.4,.4]))
        self.assertTrue(train.stopping([.5,.4,.4,.4,.4,.4]))
        self.assertFalse(train.stopping([.5,.4,.4,.4,.4,.39]))
        y = torch.randint(0,2,(2,3,2,4,4)).float()
        z = torch.randn(2,2,4,4,requires_grad=True)
        for name in train.SINGLE:
            sampler = (torch.Generator().manual_seed(1), torch.tensor(0))
            val = train.loss((z,z,z,None,0.), y, torch.ones(2), name, sampler)
            grad = torch.autograd.grad(val,z)[0]
            self.assertTrue(torch.isfinite(grad).all())
            if name == "sample":
                self.assertTrue(y[:,0].sum() <= sampler[1] < z.numel())


    def test_checkpoint_reload_and_history_variants(self):
        with torch.no_grad():
            for variant in ("combo", "no_met", "hist8"):
                original = train.Forecast(2,variant).eval()
                buf = io.BytesIO()
                torch.save(original.state_dict(), buf)
                buf.seek(0)
                replay = train.Forecast(2,variant).eval()
                replay.load_state_dict(torch.load(buf, weights_only=True, map_location="cpu"))
                x = train.snapshot(torch.randn(8,25,65,71), variant,31,32)
                a,b = original(x),replay(x)
                self.assertEqual(a[0].shape,(1,2,65,71))
                for left,right in zip(a,b):
                    torch.testing.assert_close(left,right,rtol=0,atol=0)

    def test_standardization_uses_only_train_statistics(self):
        from unittest.mock import patch
        features = np.random.default_rng(3).random((2400,1,1,25), dtype=np.float32)
        train_rows = features[24:1911].copy()
        train_rows[..., :8] = np.log1p(train_rows[..., :8])
        stats = dict(mean=train_rows.mean((0,1,2),dtype=np.float64).tolist(),
                     std=train_rows.std((0,1,2),dtype=np.float64).tolist())
        def read_fixture(path):
            return {"fixed":{"source":{}}} if path.name=="ablation_summary.json" else {"normalization":stats}
        self.addCleanup(setattr, torch.backends.cudnn, "deterministic", torch.backends.cudnn.deterministic)
        with patch.object(train.base,"load_inputs",return_value=(features,None,{})), \
             patch.object(train.base,"read",side_effect=read_fixture), \
             patch.object(train,"DEVICE","cpu"), \
             patch.object(torch.cuda,"get_device_name",return_value="mock"), \
             patch.object(torch.cuda,"is_available",return_value=True), \
             patch.object(torch,"set_num_threads"):
            x,_,first = train.prepare()
            features[1911:] = 999
            y,_,second = train.prepare()
        self.assertEqual(first["normalization"],second["normalization"])
        self.assertEqual(x.shape[0],2340-24)
        torch.testing.assert_close(x[:1887],y[:1887])
        self.assertFalse(torch.equal(x[-1],y[-1]))
