"""Check local CSV, large prediction parts and every forecast field. No network."""
from pathlib import Path
import hashlib
import json

root = Path(__file__).resolve().parents[2]
archive = root / "june_artifacts"
month = root / "results/forecast_history/june-2026"
spec = json.loads((archive / "manifest.json").read_bytes())
lock = json.loads((root / "model_training/experiments/issue10/frozen/manifest.json").read_bytes())
meta = json.loads((month / "month.json").read_bytes())
csv = json.loads((root / "model_training/csv_v2_sha256.json").read_bytes())
assert lock["freeze_id"] == meta["freeze_id"]
for file, digest in csv.items():
    raw = (root / "02_原始数据" / file).read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == digest, file
assert len(csv) == 8
print("Verified 8 CSV tables")
n = parts = 0
for product, info in meta["products"].items():
    conf = spec[product]
    for i, part in enumerate(conf["parts"]):
        file = archive / f"{product}-{i:03d}.zpart"
        assert file.stat().st_size == part["bytes"], file
        assert hashlib.sha256(file.read_bytes()).hexdigest() == part["sha256"], file
        parts += 1
    index = (month / (product + ".sha256")).read_bytes()
    assert hashlib.sha256(index).hexdigest() == info["index_sha256"]
    assert info["version"] == lock["products"][product]["version"]
    size = 65 * 71 * 3 * 4
    count = (meta["stop"] - meta["start"]) * info["heads"]
    assert count * 32 == len(index)
    total = hashlib.sha256()
    with (month / (product + ".f32")).open("rb") as f:
        for j in range(count):
            frame = f.read(size)
            assert len(frame) == size and hashlib.sha256(frame).digest() == index[j*32:j*32+32], (product,j)
            total.update(frame)
        assert not f.read(1)
    assert total.hexdigest() == conf["sha256"]
    print("Verified",product,"records",count)
    n += count
assert parts == 81 and n == 97104
print("PASS",parts,"parts,",n,"fields")
