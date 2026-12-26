#!/usr/bin/env python3
"""Train independent, chronologically streamed SGD baselines for all 34 heads.

Feature extraction is intentionally a separate M1/M2 deliverable. The input
must contain only features available strictly before each origin frame.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

import joblib
import numpy as np
import sklearn
from sklearn.linear_model import SGDClassifier
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from taskbook_split import training_ranges  # noqa: E402

CELL_COUNT = 65 * 71
VALID_STARTS = 2784
PRODUCT_ARRAYS = {
    "1h_24": ("labels_1h_24_packed", 24),
    "3h_8": ("labels_3h_8_packed", 8),
    "1h_3h": ("labels_1h_3h_packed", 2),
}


def digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def unpack_head(packed: np.ndarray) -> np.ndarray:
    return np.unpackbits(packed, axis=-1, count=CELL_COUNT, bitorder="little")


def binary_metrics(y: np.ndarray, probability: np.ndarray, threshold: float) -> dict:
    truth = y.astype(bool)
    predicted = probability >= threshold
    tp = int(np.count_nonzero(truth & predicted))
    fp = int(np.count_nonzero(~truth & predicted))
    fn = int(np.count_nonzero(truth & ~predicted))
    tn = int(np.count_nonzero(~truth & ~predicted))
    csi_denominator = tp + fp + fn
    pod_denominator = tp + fn
    far_denominator = tp + fp
    total = tp + fp + fn + tn
    random_hits = ((tp + fn) * (tp + fp) + (fp + tn) * (fn + tn)) / total if total else 0.0
    hss_denominator = tp + fn + fp + tn - random_hits
    brier = float(np.mean((probability - y) ** 2)) if len(y) else float("nan")
    ece = 0.0
    for lower in np.linspace(0, 0.9, 10):
        upper = lower + 0.1
        mask = (probability >= lower) & ((probability < upper) if upper < 1 else (probability <= upper))
        if np.any(mask):
            ece += float(np.mean(mask)) * abs(float(np.mean(probability[mask])) - float(np.mean(y[mask])))
    return {
        "samples": int(len(y)),
        "positive_rate": float(np.mean(y)) if len(y) else None,
        "threshold": threshold,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "CSI": tp / csi_denominator if csi_denominator else 0.0,
        "POD": tp / pod_denominator if pod_denominator else 0.0,
        "FAR": fp / far_denominator if far_denominator else 0.0,
        "HSS": (tp + tn - random_hits) / hss_denominator if hss_denominator else 0.0,
        "precision": tp / far_denominator if far_denominator else 0.0,
        "brier": brier,
        "ECE_10_bins": ece,
    }


def choose_validation_threshold(y: np.ndarray, probability: np.ndarray) -> tuple[float, dict]:
    best_threshold = 0.5
    best = None
    for threshold in np.linspace(0.01, 0.99, 99):
        result = binary_metrics(y, probability, float(threshold))
        if best is None or result["CSI"] > best["CSI"]:
            best_threshold, best = float(threshold), result
    return best_threshold, best


def normalize_features(batch: np.ndarray, scaler: StandardScaler) -> np.ndarray:
    values = np.asarray(batch, dtype=np.float32).reshape(-1, batch.shape[-1])
    if not np.isfinite(values).all():
        raise ValueError("feature tensor contains missing or non-finite values; handle missingness in the feature pipeline")
    return scaler.transform(values).astype(np.float32, copy=False)


def predict_split(model: SGDClassifier, scaler: StandardScaler, features: np.ndarray, packed: np.ndarray, head: int, start: int, end: int, batch_frames: int = 8):
    all_y, all_p = [], []
    for lo in range(start, end, batch_frames):
        hi = min(end, lo + batch_frames)
        x = normalize_features(features[lo:hi], scaler)
        y = unpack_head(packed[head, lo:hi]).reshape(-1)
        p = model.predict_proba(x)[:, 1]
        all_y.append(y)
        all_p.append(p)
    return np.concatenate(all_y), np.concatenate(all_p)


def evaluate_frozen(out, features, archive, manifest, ranges):
    """Explicit terminal evaluation of trusted local SGD artifacts, never refit."""
    saved = json.loads((out / "training_manifest.json").read_text(encoding="utf8"))
    if saved.get("smoke") or len(saved["heads"]) != 34:
        raise ValueError("试跑或不完整的模型不能终评")
    for key in ("features_sha256", "labels_sha256", "feature_names"):
        if saved[key] != manifest[key]:
            raise ValueError("终评输入版本不匹配")
    results = {}
    for product, (key, count) in PRODUCT_ARRAYS.items():
        packed = archive[key]
        for h in range(count):
            name = f"{product}/head_{h+1:02d}"
            record = saved["heads"][name]
            path = out / record["model_file"]
            if digest(path) != record["sha256"]:
                raise ValueError("终评权重校验失败")
            obj = joblib.load(path)
            y, p = predict_split(obj["model"], obj["scaler"], features, packed,
                                 h, *ranges["test"])
            results[name] = binary_metrics(y, p, obj["threshold"])
    with (out / "final_test.json").open("x", encoding="utf8") as stream:
        json.dump(results, stream, indent=2)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--features-npy", required=True, help="local NPY, shape (2784,65,71,F) or (2784,4615,F)")
    parser.add_argument("--feature-names", required=True, help="comma-separated names in the same order as the last feature axis")
    parser.add_argument("--labels-npz", required=True, help="output from build_lightning_products.py")
    parser.add_argument("--output-dir", required=True, help="local model output directory outside the repository")
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-frames", type=int, default=8)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--smoke", action="store_true", help="仅双头小样本训练验证")
    mode.add_argument("--final-test", action="store_true", help="仅重载可信本地冻结权重并执行终评")
    args = parser.parse_args()
    feature_names = [item.strip() for item in args.feature_names.split(",") if item.strip()]
    if not feature_names or args.epochs < 1 or args.batch_frames < 1:
        parser.error("provide feature names and positive epochs/batch-frames")
    feature_path, label_path = Path(args.features_npy), Path(args.labels_npz)
    features = np.load(feature_path, mmap_mode="r")
    if features.ndim == 4 and features.shape[1:3] == (65, 71):
        features = features.reshape(features.shape[0], CELL_COUNT, features.shape[-1])
    if features.ndim != 3 or features.shape[0] < VALID_STARTS or features.shape[1] != CELL_COUNT or features.shape[2] != len(feature_names):
        parser.error(f"feature tensor shape must be (>=2784,4615,{len(feature_names)}), got {features.shape}")
    archive = np.load(label_path, allow_pickle=False)
    ranges = training_ranges()
    if args.smoke:
        ranges = {name: (start, min(stop, start + 32))
                  for name, (start, stop) in ranges.items() if name != "test"}
    out = Path(args.output_dir)
    if not args.final_test and out.exists() and any(out.iterdir()):
        parser.error("请指定新的训练目录，避免覆盖已冻结的权重")
    out.mkdir(parents=True, exist_ok=True)
    manifest = {
        "smoke": args.smoke,
        "algorithm": "independent SGDClassifier(loss=log_loss) per target head",
        "class_imbalance": "training-derived inverse-frequency sample weights per head",
        "seed": args.seed,
        "epochs": args.epochs,
        "batch_frames": args.batch_frames,
        "feature_names": feature_names,
        "features_sha256": digest(feature_path),
        "labels_sha256": digest(label_path),
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
        "scikit_learn_version": sklearn.__version__,
        "joblib_version": joblib.__version__,
        "split_ranges_half_open": {name: list(bounds) for name, bounds in ranges.items()},
        "threshold_source": "validation only; scan 0.01 through 0.99 for maximum CSI, first threshold wins ties",
        "test_usage": "final evaluation only; test does not select threshold or fit model/scaler",
        "known_limitations": [
            "feature tensor must be produced by a separate audited pipeline using only information strictly before origin t",
            "SGD logistic baselines are initial references, not calibrated production forecasts",
            "feature normalization is fitted only on train rows; all features must already have explicit missingness handling",
        ],
        "heads": {},
    }
    try:
        if args.final_test:
            evaluate_frozen(out, features, archive, manifest, ranges)
            return 0
        for product, (array_name, head_count) in PRODUCT_ARRAYS.items():
            if args.smoke and product != "1h_3h":
                continue
            packed = archive[array_name]
            expected_shape = (head_count, VALID_STARTS, (CELL_COUNT + 7) // 8)
            if packed.shape != expected_shape:
                parser.error(f"{array_name} expected {expected_shape}, got {packed.shape}")
            for head in range(head_count):
                train_start, train_end = ranges["train"]
                scaler = StandardScaler()
                for lo in range(train_start, train_end, args.batch_frames):
                    hi = min(train_end, lo + args.batch_frames)
                    values = np.asarray(features[lo:hi], dtype=np.float32).reshape(-1, len(feature_names))
                    if not np.isfinite(values).all():
                        raise ValueError("feature tensor contains missing or non-finite training values")
                    scaler.partial_fit(values)
                positive_count = 0
                total_count = (train_end - train_start) * CELL_COUNT
                for lo in range(train_start, train_end, args.batch_frames):
                    hi = min(train_end, lo + args.batch_frames)
                    positive_count += int(unpack_head(packed[head, lo:hi]).sum())
                negative_count = total_count - positive_count
                if positive_count == 0 or negative_count == 0:
                    raise ValueError(f"{product} head {head + 1} has a single class in train")
                positive_weight = total_count / (2 * positive_count)
                negative_weight = total_count / (2 * negative_count)
                model = SGDClassifier(loss="log_loss", random_state=args.seed + head, alpha=0.0001, shuffle=False)
                first_batch = True
                for _ in range(args.epochs):
                    for lo in range(train_start, train_end, args.batch_frames):
                        hi = min(train_end, lo + args.batch_frames)
                        x = normalize_features(features[lo:hi], scaler)
                        y = unpack_head(packed[head, lo:hi]).reshape(-1)
                        sample_weights = np.where(y == 1, positive_weight, negative_weight)
                        if first_batch:
                            model.partial_fit(x, y, classes=np.array([0, 1]), sample_weight=sample_weights)
                            first_batch = False
                        else:
                            model.partial_fit(x, y, sample_weight=sample_weights)
                val_start, val_end = ranges["validation"]
                val_y, val_p = predict_split(model, scaler, features, packed, head, val_start, val_end, args.batch_frames)
                threshold, val_metrics = choose_validation_threshold(val_y, val_p)
                model_path = out / f"{product}_head_{head + 1:02d}.joblib"
                joblib.dump({"scaler": scaler, "model": model, "feature_names": feature_names, "threshold": threshold}, model_path)
                restored = joblib.load(model_path)
                x0 = normalize_features(features[val_start:val_start+1], restored["scaler"])
                replay = restored["model"].predict_proba(x0)[:, 1]
                if not np.allclose(replay, val_p[:CELL_COUNT], atol=1e-7):
                    raise ValueError("重载推理不一致")
                manifest["heads"][f"{product}/head_{head + 1:02d}"] = {
                    "train_positive_rate": positive_count / total_count,
                    "class_weights": {"negative": negative_weight, "positive": positive_weight},
                    "validation": val_metrics,
                    "threshold": threshold,
                    "sha256": digest(model_path),
                    "reload_verified": True,
                    "model_file": model_path.name,
                }
        manifest_path = out / "training_manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"ok": True, "heads_trained": len(manifest["heads"]), "manifest": str(manifest_path)}, ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 1
    finally:
        archive.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
