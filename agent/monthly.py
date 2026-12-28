"""Serve frozen June hindcasts separately from the validation-only #11 archive."""

import hashlib
import json
import math
import struct
from functools import lru_cache

import polars as pl

from agent import local_forecasts as fc
from agent import local_observations as local
from agent.data_provider import (
    DAY,
    STEP,
    DataError,
    align,
    data_dir,
    observations,
    parse_time,
    read_json,
)
from agent.forecast import HEAD_COUNTS, validity
from model_training.lei_dian_contract import make_frame

FIRST, STOP = 24, 2880
CELLS = 65 * 71
SIZE = 3 * CELLS * 4
MANIFEST = "month.json"


def enabled(directory):
    return directory is not None and (directory / MANIFEST).is_file()


@lru_cache(maxsize=3)
def _digests(path, signature, expected):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise DataError("全月预测摘要校验失败。")
    return raw


def publication(directory):
    lock = fc.manifest()
    try:
        data = fc.decode((directory / MANIFEST).read_bytes())
        if (
            data["format"] != "june-hindcast-v1"
            or data["freeze_id"] != lock["freeze_id"]
            or (data["start"], data["stop"]) != (FIRST, STOP)
            or set(data["products"]) != set(HEAD_COUNTS)
        ):
            raise ValueError
        indexes = {}
        for product, heads in HEAD_COUNTS.items():
            spec = lock["products"][product]
            info = data["products"][product]
            count = (STOP - FIRST) * heads
            if (
                info["version"] != spec["version"]
                or info["heads"] != heads
                or (directory / (product + ".f32")).stat().st_size != count * SIZE
            ):
                raise ValueError
            path = directory / (product + ".sha256")
            st = path.stat()
            if st.st_size != count * 32:
                raise ValueError
            indexes[product] = _digests(
                path, (st.st_ino, st.st_mtime_ns, st.st_ctime_ns), info["index_sha256"]
            )
        return lock, indexes
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise DataError("全月预测文件缺失或与冻结版本不符。") from exc


def policy(lock, product, head):
    spec = lock["products"][product]
    h = spec["heads"][head - 1]
    method = spec["method"]
    values = h["methods"][method]
    return dict(
        product=product,
        head=head,
        stage="frozen",
        data_version="csv-v2-202606",
        model_version=spec["version"],
        threshold=fc.float32(values["threshold"]),
        threshold_source="maxCSI-" + spec["scan_sha256"],
        calibration_version=method + "-" + values["parameter_sha256"],
        calibration_source="val-" + lock["freeze_id"],
    )


def ranges(directory):
    lock, _ = publication(directory)
    start = (DAY + FIRST * STEP).isoformat()
    for product, heads in sorted(HEAD_COUNTS.items()):
        for head in range(1, heads + 1):
            window = validity(start, product, head)
            yield dict(
                **policy(lock, product, head),
                start=start,
                frames=STOP - FIRST,
                end_exclusive=(DAY + STOP * STEP).isoformat(),
                first_valid_start=window["valid_start"],
                first_valid_end=window["valid_end"],
                window_kind="累计" if product == "1h_3h" else "逐段",
                count_available=True,
                intensity_available=True,
            )


@lru_cache(maxsize=1)
def frame_counts(src):
    """Counts for the existing full-range timeline, indexed from June 1 midnight."""
    totals = [0] * STOP
    for event in src.events(src.start, src.end):
        totals[(event["event_time"] - DAY) // STEP] += 1
    return totals


def risks(probability, src):
    lines = local.read_table(
        data_dir(),
        local.LINES,
        {"line_id": pl.String, "voltage_kv": pl.Float64, "historical_fault_count": pl.Int64},
        read_json(local.MANIFEST),
    )
    rows, factors = [], {}
    for key, kv, faults in lines.iter_rows():
        values = [probability[i] for i in src.line(key)["cells"]]
        mean = math.fsum(values) / len(values)
        f = factors[key] = fc.risk_factors(kv, faults)
        score = mean * f["voltage_factor"] * f["history_factor"]
        rows.append(
            fc.Risk(
                line_id=key,
                tower_count=len(values),
                tower_prob_mean=mean,
                risk_score=score,
                risk_level=fc.risk_level(score),
                exposed_towers=sum(p >= 0.35 for p in values),
            )
        )
    return sorted(rows, key=lambda r: (-r.risk_score, r.line_id)), factors


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def lookup(directory, time, selection):
    dt = align(parse_time(time))
    product, head = selection["product"], selection["head"]
    window = validity(time, product, head)
    t = (dt - DAY) // STEP
    if not FIRST <= t < STOP:
        raise DataError(
            "全月回算起报范围为 6 月 1 日 06:00 至 6 月 30 日 23:45，需 6 小时历史输入。"
        )
    lock, indexes = publication(directory)
    j = (t - FIRST) * HEAD_COUNTS[product] + head - 1
    name = product + ".f32"
    try:
        with (directory / name).open("rb") as fp:
            fp.seek(j * SIZE)
            raw = fp.read(SIZE)
    except OSError as exc:
        raise DataError("全月预测读取失败。") from exc
    if len(raw) != SIZE or hashlib.sha256(raw).digest() != indexes[product][j * 32 : j * 32 + 32]:
        raise DataError("所选时次或预测头的数据校验失败。")
    fields = struct.unpack(f"<{3 * CELLS}f", raw)
    probs = fields[:CELLS]
    if max(probs) > 1 or any(not math.isfinite(v) or v < 0 for v in fields):
        raise DataError("预测格点数值越界。")

    def grid(offset):
        return [list(fields[i : i + 71]) for i in range(offset, offset + CELLS, 71)]

    config = policy(lock, product, head)
    frame = make_frame(
        dt.isoformat(), product, grid(0), mock=False, model_version=config["model_version"]
    )
    identity = fc.Identity(
        **config, frame_time=dt.isoformat(), frame_sha256=digest(frame), **window
    )
    src = observations()
    rows, factors = risks(probs, src)
    side = fc.Sidecar(
        identity=identity,
        risks=rows,
        conditional_count=grid(CELLS),
        conditional_peak_ka=grid(2 * CELLS),
    )
    split = next(
        (
            k
            for k, (a, b) in lock["split"]["leakage_safe_start_ranges_half_open"].items()
            if a <= t < b
        ),
        "outside_evaluation",
    )
    meta = dict(
        identity.model_dump(),
        sidecar_sha256=digest(side.model_dump()),
        is_mock=False,
        requested_time=time,
        window_kind="累计" if product == "1h_3h" else "逐段",
        hindcast=True,
        origin_split=split,
        verification_available=parse_time(window["valid_end"]) <= src.end,
    )
    sources = [MANIFEST, name, product + ".sha256", local.LINES, local.TOWERS, fc.LOCK_FILE]
    # Keep explanation fields separate from the published sidecar and its digest.
    ranked = [dict(r.model_dump(), factors=factors[r.line_id]) for r in rows]
    return meta, probs, ranked, side, sources, frame
