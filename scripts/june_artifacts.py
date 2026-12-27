"""Losslessly package and restore large local June artifacts with Python 3.10+."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "june_artifacts"
INDEX = ARCHIVE / "manifest.json"
TARGETS = {
    "features": "model_training/local_outputs/issue6_v2/features.npy",
    **{p: f"results/forecast_history/june-2026/{p}.f32" for p in ("1h_3h", "3h_8", "1h_24")},
}
BLOCK = 64 * 1024 * 1024


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def file_hash(path):
    obj = hashlib.sha256()
    with path.open("rb") as f:
        for raw in iter(lambda: f.read(4 * 1024 * 1024), b""):
            obj.update(raw)
    return obj.hexdigest()


def filename(key, i):
    return ARCHIVE / f"{key}-{i:03d}.zpart"


def compress_block(job):
    key, i, path = job
    with path.open("rb") as f:
        f.seek(i * BLOCK)
        raw = f.read(BLOCK)
    # Transpose byte lanes for compression. No float conversions or rounding.
    compressed = zlib.compress(b"".join(raw[j::4] for j in range(4)), 4)
    outfile = filename(key, i)
    if outfile.exists():
        if file_hash(outfile) != sha(compressed):
            raise ValueError(f"Refusing to overwrite {outfile}")
    else:
        outfile.write_bytes(compressed)
    return dict(sha256=sha(compressed), bytes=len(compressed), raw_sha256=sha(raw))


def pack():
    ARCHIVE.mkdir(exist_ok=True)
    if INDEX.exists():
        raise FileExistsError(INDEX)
    index = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for key, name in TARGETS.items():
            path = ROOT / name
            n = path.stat().st_size
            if n % 4:
                raise ValueError(name)
            jobs = [(key, i, path) for i in range((n + BLOCK - 1) // BLOCK)]
            parts = list(pool.map(compress_block, jobs))
            index[key] = dict(path=name, bytes=n, sha256=file_hash(path), parts=parts)
            print(key, n, "->", sum(v["bytes"] for v in parts), flush=True)
    INDEX.write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8")


def unpack(key, spec, target=None):
    digest = hashlib.sha256()
    total = 0
    for i, entry in enumerate(spec["parts"]):
        part = filename(key, i)
        if not part.is_file() or part.stat().st_size != entry["bytes"]:
            raise ValueError(f"{part.name} missing or incomplete. Run git lfs pull.")
        compressed = part.read_bytes()
        if sha(compressed) != entry["sha256"]:
            raise ValueError(f"Checksum mismatch: {part}")
        size = min(spec["bytes"] - total, BLOCK)
        stream = zlib.decompressobj()
        data = stream.decompress(compressed, size + 1)
        if len(data) != size or size % 4 or not stream.eof or stream.unused_data:
            raise ValueError(part)
        raw = bytearray(size)
        for j in range(4):
            raw[j::4] = data[j*size//4:(j+1)*size//4]
        if sha(raw) != entry["raw_sha256"]:
            raise ValueError(part)
        digest.update(raw)
        total += size
        if target is not None:
            target.write(raw)
    if total != spec["bytes"] or digest.hexdigest() != spec["sha256"]:
        raise ValueError("Whole-file checksum mismatch: " + key)


def restore(*, dashboard=False, verify=False):
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    for key, name in TARGETS.items():
        if dashboard and key == "features":
            continue
        path = ROOT / name
        spec = index[key]
        if spec["path"] != name or not 0 < spec["bytes"] < 4 * 1024**3:
            raise ValueError(name)
        if path.exists():
            if path.stat().st_size != spec["bytes"] or file_hash(path) != spec["sha256"]:
                raise ValueError(f"Different local data, refusing to overwrite: {name}")
        elif not verify:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
                tmp = Path(temp.name)
                try:
                    unpack(key, spec, temp)
                except BaseException:
                    temp.close()
                    tmp.unlink(missing_ok=True)
                    raise
            if path.exists():
                tmp.unlink()
                raise FileExistsError(name)
            os.replace(tmp, path)
        if verify:
            unpack(key, spec)
        print("Verified" if verify else "Ready", name, spec["sha256"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--pack", action="store_true")
    mode.add_argument("--verify", action="store_true")
    mode.add_argument("--dashboard", action="store_true")
    args = parser.parse_args()
    if args.pack:
        pack()
    else:
        restore(verify=args.verify, dashboard=args.dashboard)
