"""Read a local #11 export. Schema 1.0.0 carries the grid, not the official line scores."""

import hashlib
import json
import math
import os
import struct
from copy import deepcopy
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import polars as pl
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import BaseModel, ConfigDict, Field

from agent import local_observations as local
from agent import summaries
from agent.data_provider import (
    DAY,
    ROOT,
    SCHEMA,
    STEP,
    DataError,
    ToolInputError,
    align,
    data_dir,
    data_source,
    observations,
    parse_time,
    read_json,
)
from agent.forecast import Product, validity

INDEX = "index.json"
LOCK_FILE = "model_training/experiments/issue10/frozen/manifest.json"
Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")]
Digest = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Number = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)


class Identity(Strict):
    frame_time: str
    product: Product
    head: int
    valid_start: str
    valid_end: str
    model_version: Name
    calibration_version: Name
    calibration_source: Name
    threshold: float = Field(ge=0, le=1, allow_inf_nan=False)
    threshold_source: Name
    stage: Literal["validation", "frozen"]
    data_version: Literal["csv-v2-202606"]
    frame_sha256: Digest


class Entry(Strict):
    stem: Name
    identity: Identity
    sidecar_sha256: Digest


class Index(Strict):
    schema_version: Literal["m6-index-1"]
    entries: list[Entry]


class Risk(Strict):
    line_id: Name
    tower_count: int = Field(gt=0)
    tower_prob_mean: float = Field(ge=0, le=1, allow_inf_nan=False)
    exposed_towers: int = Field(ge=0)
    risk_score: Number
    risk_level: Literal["红", "橙", "黄", "蓝"]


class Sidecar(Strict):
    identity: Identity
    risks: list[Risk]
    # Only conditional model outputs in physical units. Observed targets are never inputs.
    conditional_count: list[list[Number]] | None = None
    conditional_peak_ka: list[list[Number]] | None = None


def root():
    path = os.getenv("LIGHTNING_FORECAST_DIR", "").strip()
    return ROOT / path if path and data_source() == "local" else None


def timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None or "T" not in value:
        raise ValueError
    return parse_time(value)


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def decode(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)


def float32(value):
    """Match the published threshold and peak-current precision in #33."""
    return struct.unpack("f", struct.pack("f", value))[0]


@lru_cache(maxsize=1)
def _manifest(raw):
    lock = decode(raw)
    key = lock.pop("freeze_id")
    payload = json.dumps(
        lock, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    if hashlib.sha256(payload.encode()).hexdigest() != key:
        raise DataError("冻结清单摘要不符，请还原 #10 的正式版本。")
    return dict(lock, freeze_id=key)


def manifest():
    try:
        return _manifest((ROOT / LOCK_FILE).read_bytes())
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise DataError("模型冻结清单不可用，请检查 #10 的交付文件。") from None


def check_frozen(meta, dt):
    """An export cannot declare itself frozen without matching the repository lock."""
    lock = manifest()
    try:
        spec = lock["products"][meta.product]
        head = spec["heads"][meta.head - 1]
        method = spec["method"]
        policy = head["methods"][method]
        lo, hi = lock["split"]["leakage_safe_start_ranges_half_open"]["validation"]
        start, end = timestamp(meta.valid_start), timestamp(meta.valid_end)
        if not (
            lo <= (dt - DAY) // STEP < hi
            and head["head"] == meta.head
            and head["window"] == [(start - dt) // STEP, (end - dt) // STEP]
            and meta.model_version == spec["version"]
            and meta.calibration_version == method + "-" + policy["parameter_sha256"]
            and meta.calibration_source == "val-" + lock["freeze_id"]
            and meta.threshold_source == "maxCSI-" + spec["scan_sha256"]
            and meta.threshold == float32(policy["threshold"])
        ):
            raise DataError("模型版本、起报范围、预测头、校准或阈值与 #10 冻结清单不一致。")
    except (IndexError, KeyError, ValueError, TypeError, OverflowError):
        raise DataError("模型冻结清单的产品或预测头配置不完整。") from None


def catalog(directory):
    try:
        return _catalog((directory / INDEX).read_bytes())
    except OSError:
        raise DataError("预测索引不可用，请检查 index.json。") from None


@lru_cache(maxsize=1)
def _catalog(raw):
    """Normalize equivalent timezone spellings before checking for ambiguous keys."""
    try:
        index = Index.model_validate(decode(raw))
        entries = {}
        stems = set()
        for item in index.entries:
            meta = item.identity
            dt = timestamp(meta.frame_time)
            key = dt, meta.product, meta.head
            if key in entries or item.stem.casefold() in stems:
                raise DataError("预测索引存在重复起报、产品、头或文件名，无法唯一定位。")
            window = validity(dt.isoformat(), meta.product, meta.head)
            if (
                dt != align(dt)
                or not local.LocalObservations.start <= dt < local.LocalObservations.end
                or any(
                    timestamp(getattr(meta, k)).isoformat() != value for k, value in window.items()
                )
            ):
                raise DataError("预测起报未对齐、越界或有效窗口与产品预测头不符。")
            entries[key] = item
            stems.add(item.stem.casefold())
        return entries
    except ToolInputError:
        raise
    except (OSError, ValueError, OverflowError, RecursionError):
        raise DataError("预测索引不可用，请核对 index.json 的版本、时区和字段。") from None


def checked_bytes(path, digest):
    try:
        raw = path.read_bytes()
    except OSError:
        raise DataError("预测帧或配套风险表不可用，请检查本地导出文件。") from None
    if hashlib.sha256(raw).hexdigest() != digest:
        raise DataError("预测帧或风险表与索引校验值不符，请重新核对同版导出。")
    return raw


def risk_level(score):
    return "红" if score >= 0.5 else "橙" if score >= 0.35 else "黄" if score >= 0.2 else "蓝"


def risk_factors(voltage, faults):
    return dict(
        voltage_kv=voltage,
        historical_fault_count=faults,
        voltage_factor=voltage / 10,
        history_factor=1 + min(faults, 5) * 0.04,
    )


def check_risks(rows, probs, src):
    """Reconcile every published row, including towers sharing a cell, before slicing Top-N."""
    lines = local.read_table(
        data_dir(),
        local.LINES,
        {
            "line_id": pl.String,
            "voltage_kv": pl.Float64,
            "historical_fault_count": pl.Int64,
        },
        read_json(local.MANIFEST),
    )
    by_id = {row.line_id: row for row in rows}
    factors = {}
    if len(by_id) != len(rows) or by_id.keys() != src.lines.keys():
        raise DataError("风险表重复、缺少线路或与本地台账不符。")
    for line in lines.iter_rows(named=True):
        row = by_id[line["line_id"]]
        voltage, faults = line["voltage_kv"], line["historical_fault_count"]
        values = [probs[c] for c in src.line(row.line_id)["cells"]]
        mean = math.fsum(values) / len(values)
        f = factors[row.line_id] = risk_factors(voltage, faults)
        score = mean * f["voltage_factor"] * f["history_factor"]
        if (
            not math.isfinite(voltage)
            or voltage <= 0
            or faults < 0
            or row.tower_count != len(values)
            or row.exposed_towers != sum(p >= 0.35 for p in values)
            or not math.isclose(row.tower_prob_mean, mean, abs_tol=1e-7)
            or not math.isclose(row.risk_score, score, abs_tol=1e-7)
            or row.risk_level != risk_level(score)
            or row.risk_level != risk_level(row.risk_score)
        ):
            raise DataError("风险表与原始概率或全量杆塔复算不符，请核对均值、系数、等级及暴露数。")
    return [
        dict(r.model_dump(), factors=factors[r.line_id])
        for r in sorted(rows, key=lambda r: (-r.risk_score, r.line_id))
    ]


@lru_cache(maxsize=1)
def frame_validator():
    schema = read_json(ROOT / SCHEMA)
    # Check the 4,615 numeric leaves in parse_pair instead of walking jsonschema
    # for each scalar. Keep both array shape checks and any future schema changes.
    row = schema["properties"]["probability_grid"]["items"]
    if row["items"] == {"type": "number", "minimum": 0, "maximum": 1}:
        del row["items"]
    return Draft202012Validator(schema, format_checker=FormatChecker())


@lru_cache(maxsize=8)
def parse_pair(frame_bytes, side_bytes):
    # Cache only by exact input bytes. Re-read and verify hashes on every lookup.
    frame = decode(frame_bytes)
    side = Sidecar.model_validate(decode(side_bytes))
    if not frame_validator().is_valid(frame) or frame["is_mock"] is not False:
        raise DataError("本地预测帧未通过 1.0.0 校验，禁止混用模拟帧。")
    if any(p["cell_id"] != p["row"] * 71 + p["col"] for p in frame["lightning_points"]):
        raise DataError("帧内落雷点与西南原点格点编号不一致。")
    probs = tuple(p for row in frame["probability_grid"] for p in row)
    if not all(type(p) in (float, int) and 0 <= p <= 1 for p in probs):
        raise DataError("预测概率非有限值或越界。")
    for grid in (side.conditional_count, side.conditional_peak_ka):
        if grid is not None and (len(grid) != 65 or any(len(row) != 71 for row in grid)):
            raise DataError("次数或强度预测的网格尺寸错误。")
    return frame, probs, side


def load_entry(directory: Path, entry: Entry):
    identity = entry.identity
    dt = timestamp(identity.frame_time)
    if identity.stage == "frozen":
        check_frozen(identity, dt)
    frame_file = entry.stem + ".frame.json"
    side_file = entry.stem + ".sidecar.json"
    try:
        frame, probs, side = parse_pair(
            checked_bytes(directory / frame_file, identity.frame_sha256),
            checked_bytes(directory / side_file, entry.sidecar_sha256),
        )
        if (
            side.identity != identity
            or timestamp(frame["frame_time"]) != dt
            or frame["product"] != identity.product
            or frame["model_version"] != identity.model_version
        ):
            raise DataError("帧、预测头、模型版本或校准阈值与风险表不一致。")
        rows = check_risks(side.risks, probs, observations())
    except (ValueError, OverflowError, TypeError, KeyError, RecursionError):
        raise DataError("预测或配套风险表字段无效，请核对模型输出。") from None
    meta = identity.model_dump()
    meta.update(
        frame_time=dt.isoformat(),
        is_mock=False,
        sidecar_sha256=entry.sidecar_sha256,
        **validity(dt.isoformat(), identity.product, identity.head),
    )
    meta["window_kind"] = "累计" if identity.product == "1h_3h" else "逐段"
    sources = [INDEX, frame_file, side_file, local.LINES, local.TOWERS]
    if identity.stage == "frozen":
        sources.append(LOCK_FILE)
    return meta, probs, rows, side, sources, frame


def locate(time, forecast):
    directory = root()
    if directory is None:
        raise DataError("本地预测不可用，请配置 LIGHTNING_FORECAST_DIR 和同版风险表。")
    if not forecast:
        raise ToolInputError("请明确预测产品和预测头，例如 3h_8 第 1 头。")
    dt = align(parse_time(time))
    validity(time, **forecast)
    item = catalog(directory).get((dt, forecast["product"], forecast["head"]))
    if not item:
        raise DataError("该起报帧、产品或预测头不可用，请查询可用预测范围。")
    return directory, item


def lookup(time, forecast):
    from agent import monthly

    directory = root()
    if monthly.enabled(directory) and forecast:
        return monthly.lookup(directory, time, forecast)
    directory, item = locate(time, forecast)
    meta, probs, rows, side, sources, frame = load_entry(directory, item)
    return dict(meta, requested_time=time), probs, rows, side, sources, frame


def dashboard(time, forecast):
    meta, _, rows, side, sources, frame = lookup(time, forecast)
    return dict(
        ok=True,
        meta=meta,
        sources=sources,
        # Legacy three-level probabilities cannot represent the official M4 ranking.
        frame=dict(frame, line_risks=[], lightning_points=[]),
        units={"conditional_count": "次", "conditional_peak_ka": "kA"},
        rank=rows,
        conditional_count=side.conditional_count,
        conditional_peak_ka=side.conditional_peak_ka,
    )


def _publication_signature(directory):
    """Detect changes to sibling pairs without decoding the entire day on every tool call."""
    try:
        index = (directory / INDEX).read_bytes()
        entries = _catalog(index)
        files = []
        for entry in entries.values():
            for suffix in (".frame.json", ".sidecar.json"):
                stat = (directory / (entry.stem + suffix)).stat()
                files.append((stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
        lock = (
            (ROOT / LOCK_FILE).read_bytes()
            if any(e.identity.stage == "frozen" for e in entries.values())
            else None
        )
        return index, tuple(files), lock, observations()
    except OSError:
        raise DataError("预测索引、冻结清单或配套文件不可用，预测工具已停用。") from None


@lru_cache(maxsize=1)
def _check_publication(directory, signature):
    # Cache only successful checks of a stable publication. The requested pair
    # still goes through checked_bytes and check_risks on every individual read.
    ranges, errors = coverage()
    if errors or not ranges:
        raise DataError("本地预测不可用，预测工具已停用。" + "；".join(errors))
    if signature != _publication_signature(directory):
        raise DataError("预测文件在核验期间发生变化，请重新查询。")
    return ranges


def validated_ranges():
    """Use the same stable publication as prediction tools, without exposing cached lists."""
    directory = root()
    if directory is None:
        return [], []
    from agent import monthly

    if monthly.enabled(directory):
        return coverage()
    try:
        return deepcopy(_check_publication(directory, _publication_signature(directory))), []
    except (DataError, ToolInputError) as exc:
        # Preserve partial coverage for diagnostics. Never enable a damaged publication.
        ranges, errors = coverage()
        return ranges, errors or [str(exc)]


def require_available():
    directory = root()
    if directory is None:
        raise DataError("本地预测不可用，请配置 LIGHTNING_FORECAST_DIR 和同版风险表。")
    from agent import monthly

    if monthly.enabled(directory):
        monthly.publication(directory)
        return
    _check_publication(directory, _publication_signature(directory))


def coverage():
    """Do not bridge a missing origin, changed policy or missing conditional field."""
    directory = root()
    if directory is None:
        return [], []
    from agent import monthly

    try:
        if monthly.enabled(directory):
            return list(monthly.ranges(directory)), []
        entries = catalog(directory)
    except (DataError, ToolInputError) as exc:
        return [], [str(exc)]
    ranges, errors = [], set()
    previous = None
    for key, entry in sorted(entries.items(), key=lambda pair: (pair[0][1:], pair[0][0])):
        try:
            meta, _, _, side, _, _ = load_entry(directory, entry)
        except (DataError, ToolInputError) as exc:
            errors.add(str(exc))
            continue
        fields = {
            k: v
            for k, v in meta.items()
            if k
            not in {
                "frame_time",
                "frame_sha256",
                "sidecar_sha256",
                "valid_start",
                "valid_end",
                "is_mock",
            }
        }
        fields.update(
            count_available=side.conditional_count is not None,
            intensity_available=side.conditional_peak_ka is not None,
        )
        dt = key[0]
        if previous != fields or ranges[-1]["end_exclusive"] != dt.isoformat():
            ranges.append(
                dict(
                    fields,
                    start=dt.isoformat(),
                    frames=0,
                    first_valid_start=meta["valid_start"],
                    first_valid_end=meta["valid_end"],
                )
            )
        ranges[-1].update(end_exclusive=(dt + STEP).isoformat(), frames=ranges[-1]["frames"] + 1)
        previous = fields
    if errors:
        # A fresh capability scan supersedes cached file metadata, even on a
        # filesystem where an in-place replacement kept its size and timestamp.
        _check_publication.cache_clear()
    return ranges, sorted(errors)


def auxiliary(side, cells):
    result = {}
    for key, grid, unit in (
        ("count", side.conditional_count, "次"),
        ("intensity", side.conditional_peak_ka, "kA"),
    ):
        if grid is None:
            result[key] = None
        else:
            values = [grid[c // 71][c % 71] for c in cells]
            result[key] = dict(unit=unit, mean=math.fsum(values) / len(values), maximum=max(values))
    return result


def result(name, args):
    """Project a verified pair into the same three tool contracts as offline mode."""
    meta, probs, rows, side, sources, _ = lookup(args["time"], args.get("forecast"))
    line, cell = args.get("line_id"), args.get("cell_id")
    top = args.get("top_n", 5)
    if line is not None:
        corridor = sorted(set(observations().line(line)["cells"]))
    if name == "query_grid_probability":
        if line is not None and cell is not None:
            raise ToolInputError("线路和单格点请任选一种范围。")
        cells = (
            corridor if line is not None else ([cell] if cell is not None else range(len(probs)))
        )
        best = sorted(cells, key=lambda c: (-probs[c], c))[:top]
        threshold = args.get("threshold")
        if threshold is None:
            threshold = meta["threshold"]
        data = dict(
            meta,
            line_id=line,
            cell_id=cell,
            prob_mean=math.fsum(probs[c] for c in cells) / len(cells),
            prob_max=probs[best[0]],
            query_threshold=threshold,
            cells_ge_threshold=sum(probs[c] >= threshold for c in cells),
            cells_ge_expose=sum(probs[c] >= 0.35 for c in cells),
            top_cells=[dict(cell_id=c, probability=probs[c]) for c in best],
            **auxiliary(side, cells),
        )
    else:
        for row in rows:
            row["is_mock"] = False
            row["verdict"] = summaries.verdict(row)
        if name == "assess_line_risk":
            data = dict(meta, **next(r for r in rows if r["line_id"] == line))
        elif name == "rank_risk_lines":
            dist = {level: sum(r["risk_level"] == level for r in rows) for level in "红橙黄蓝"}
            data = dict(meta, rank=rows[:top], level_distribution=dist)
        else:
            raise DataError("本地预测仅支持格点、线路风险和排行。")
    return data, summaries.RENDERERS[name](data), sources
