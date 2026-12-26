"""Replay only the three previously frozen training recipes. No test evaluation."""

import json
import tempfile
from pathlib import Path

import torch
import train_followup
import train_storm
from issue10_freeze import LOCAL, TRAIN, VAL, base, load_lock


def repeat():
    lock, _ = load_lock()
    records = {}
    x, archive, prior = train_storm.load_data(base.LOCAL / "storm_v1")
    with archive, tempfile.TemporaryDirectory(dir=base.LOCAL) as scratch:
        root = Path(scratch)
        for line, item in lock["products"].items():
            seed = lock["seed"]
            train, val = [base.targets(archive, line, *s).cuda() for s in (TRAIN, VAL)]
            case = item["model"]
            if line == "1h_24":
                train_followup.fit(root, line, seed, x, train, val, True)
            else:
                train_storm.fit(root, line, seed, case, x, train, val, prior)
            del train, val
            new = root / case / item["variant"] / f"{line}_{seed}" / "model.pt"
            old = base.ROOT / item["component"]["weights"]

            def state(path):
                return torch.load(path, map_location="cpu", weights_only=True)

            left, right = state(old), state(new)
            base.require(left.keys() == right.keys(), "参数结构不符")
            max_error = max(float((left[k].double() - right[k].double()).abs().max()) for k in left)
            orig, rec = (base.read(p.with_name("run.json")) for p in (old, new))
            records[line] = dict(
                model_version=item["version"],
                frozen_sha256=base.digest(old),
                repeat_sha256=base.digest(new),
                chosen=rec["chosen"],
                epochs=rec["epochs"],
                tensors=len(left),
                max_abs_difference=max_error,
                validation_max_difference=max(
                    abs(a["validation"] - b["validation"])
                    for a, b in zip(orig["curve"], rec["curve"], strict=True)
                ),
                same_epoch=rec["chosen"] == orig["chosen"],
                seconds=rec["curve"][-1]["seconds"],
            )
            print(line, records[line], flush=True)
    payload = dict(freeze_id=lock["freeze_id"], seed=seed, test_evaluated=False, products=records)
    (LOCAL / "repeat_audit.json").write_text(
        json.dumps(payload, indent=2, allow_nan=False), encoding="utf8"
    )


if __name__ == "__main__":
    try:
        repeat()
    except (OSError, RuntimeError, ValueError, KeyError) as exc:
        raise SystemExit(f"训练复验失败，保留原冻结版本。{exc}") from exc
