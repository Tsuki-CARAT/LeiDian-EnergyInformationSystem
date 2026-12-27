import asyncio
import csv
import hashlib
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from starlette.requests import Request
from starlette.responses import JSONResponse

import realtime.observations as observations
import realtime.replay_gateway as gateway
from realtime.observations import CsvObservationProvider, ObservationDataError, observation_provider

HEADER = "time,lon,lat,x_m,y_m,current_ka,stroke_type,row,col,cell_id,in_grid\n"
LOCAL = observations.LOCAL


def write_source(tmp_path: Path, rows: list[str]) -> Path:
    data_dir = tmp_path / "02_原始数据"
    data_dir.mkdir(parents=True, exist_ok=True)
    path = data_dir / "lightning_points_202606.csv"
    path.write_text(HEADER + "\n".join(rows) + "\n", encoding="utf-8")
    return data_dir


def normalized_sha256(path: Path) -> str:
    normalized = path.read_bytes().replace(bytes([13, 10]), bytes([10]))
    return hashlib.sha256(normalized).hexdigest()


def write_manifest(path: Path, source: Path, digest: str | None = None) -> None:
    path.write_text(
        json.dumps({"lightning_points_202606.csv": digest or normalized_sha256(source)}),
        encoding="utf-8",
    )


def test_frame_summary_separates_all_and_in_grid_polarity_and_peak(tmp_path):
    data_dir = write_source(
        tmp_path,
        [
            "2026-06-01 08:01:02.000,0,0,0,0,12.5,主放电,2,3,145,1",
            "2026-06-01 08:04:00.000,0,0,0,0,-4.0,后续第1次回击,2,3,145,1",
            "2026-06-01 08:09:00.000,0,0,0,0,0.0,单次回击,2,4,146,1",
            "2026-06-01 08:12:00.000,0,0,0,0,50.0,单次回击,65,0,4615,0",
            "2026-06-01 08:14:59.000,0,0,0,0,-18.0,单次回击,65,1,4616,0",
        ],
    )
    provider = CsvObservationProvider(data_dir=data_dir)

    frame = provider.day_frame("2026-06-01", 32)
    summary = frame["summary"]

    assert frame["schema_version"] == "observation.frame.v2"
    assert provider.capabilities()["polarity_available"] is True
    assert summary == {
        "event_count": 5,
        "in_grid_count": 3,
        "out_of_grid_count": 2,
        "positive_count": 1,
        "negative_count": 1,
        "zero_current_count": 1,
        "all_positive_count": 2,
        "all_negative_count": 2,
        "all_zero_current_count": 1,
        "max_abs_current_ka": 12.5,
        "all_max_abs_current_ka": 50.0,
        "polarity_available": True,
    }


@pytest.mark.parametrize(
    ("day", "message"),
    [
        ("2026-06-31", "日期格式无效，请使用 YYYY-MM-DD。"),
        ("2026-6-1", "日期格式无效，请使用 YYYY-MM-DD。"),
        ("2026-06-02", "所选日期超出历史观测数据范围。"),
    ],
)
def test_replay_rejects_invalid_or_out_of_range_day_before_sse(tmp_path, monkeypatch, day, message):
    data_dir = write_source(
        tmp_path,
        ["2026-06-01 08:01:02.000,0,0,0,0,12.5,主放电,2,3,145,1"],
    )
    provider = CsvObservationProvider(data_dir=data_dir)
    monkeypatch.setattr(gateway, "observation_provider", lambda: provider)
    request = Request(
        {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/observations/replay",
            "raw_path": b"/api/observations/replay",
            "query_string": b"",
            "headers": [],
            "server": ("test", 80),
            "client": ("test", 1234),
            "root_path": "",
        }
    )
    response = asyncio.run(
        gateway.observations_replay(request, day=day, speed=100, start=0, loop=0)
    )
    assert isinstance(response, JSONResponse)
    assert response.status_code == 422
    assert json.loads(response.body)["error"] == message


def test_day_frame_rejects_out_of_range_date(tmp_path):
    data_dir = write_source(
        tmp_path,
        ["2026-06-01 08:01:02.000,0,0,0,0,12.5,主放电,2,3,145,1"],
    )
    provider = CsvObservationProvider(data_dir=data_dir)

    with pytest.raises(ObservationDataError, match="所选日期超出历史观测数据范围"):
        provider.day_frame("2026-06-02", 0)


def test_provider_reloads_when_source_version_changes(tmp_path, monkeypatch):
    rows = ["2026-06-01 08:01:02.000,0,0,0,0,12.5,主放电,2,3,145,1"]
    data_dir = write_source(tmp_path, rows)
    source = data_dir / "lightning_points_202606.csv"
    manifest = tmp_path / "csv_v2_sha256.json"
    write_manifest(manifest, source)
    monkeypatch.setattr(observations, "MANIFEST", manifest)
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(data_dir))
    observation_provider.cache_clear()
    try:
        first = observation_provider()
        assert first.capabilities()["event_count"] == 1

        write_source(
            tmp_path,
            rows + ["2026-06-01 08:14:59.000,0,0,0,0,-4.0,单次回击,2,4,146,1"],
        )
        write_manifest(manifest, source)

        second = observation_provider()
        assert second is not first
        assert second.capabilities()["event_count"] == 2
    finally:
        observation_provider.cache_clear()


def test_provider_rejects_source_that_does_not_match_version_manifest(tmp_path, monkeypatch):
    data_dir = write_source(
        tmp_path,
        ["2026-06-01 08:01:02.000,0,0,0,0,12.5,主放电,2,3,145,1"],
    )
    manifest = tmp_path / "csv_v2_sha256.json"
    write_manifest(manifest, data_dir / "lightning_points_202606.csv", "0" * 64)
    monkeypatch.setattr(observations, "MANIFEST", manifest)
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(data_dir))
    observation_provider.cache_clear()
    try:
        with pytest.raises(ObservationDataError, match="数据版本校验失败"):
            observation_provider()
    finally:
        observation_provider.cache_clear()


def test_provider_rejects_changed_content_when_filesystem_stat_is_unchanged(tmp_path, monkeypatch):
    import os

    data_dir = write_source(
        tmp_path,
        ["2026-06-01 08:01:02.000,0,0,0,0,12.5,主放电,2,3,145,1"],
    )
    source = data_dir / "lightning_points_202606.csv"
    manifest = tmp_path / "csv_v2_sha256.json"
    write_manifest(manifest, source)
    monkeypatch.setattr(observations, "MANIFEST", manifest)
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(data_dir))
    observation_provider.cache_clear()
    try:
        assert observation_provider().capabilities()["event_count"] == 1
        source_stat = source.stat()
        source.write_bytes(source.read_bytes().replace(b"12.5", b"13.5"))
        os.utime(source, ns=(source_stat.st_atime_ns, source_stat.st_mtime_ns))

        with pytest.raises(ObservationDataError, match="数据版本校验失败"):
            observation_provider()
    finally:
        observation_provider.cache_clear()


def _empty_expected_window():
    return {
        "event_count": 0,
        "in_grid_count": 0,
        "out_of_grid_count": 0,
        "positive_count": 0,
        "negative_count": 0,
        "zero_current_count": 0,
        "all_positive_count": 0,
        "all_negative_count": 0,
        "all_zero_current_count": 0,
        "max_abs_current_ka": None,
        "all_max_abs_current_ka": None,
    }


def test_every_full_month_window_reconciles_with_csv(monkeypatch):
    source = observations.ROOT / "02_原始数据" / "lightning_points_202606.csv"
    if not source.is_file():
        # Sparse checkouts keep the teaching package outside the repository.
        try:
            source = observations.configured_data_dir() / source.name
        except observations.DataError:
            pytest.skip("No local lightning CSV configured")
        if not source.is_file():
            pytest.skip("Configured lightning CSV is unavailable")
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(source.parent))
    observation_provider.cache_clear()
    try:
        provider = observation_provider()
        assert provider.frame_count == 2880
        expected = defaultdict(_empty_expected_window)
        with source.open("r", encoding="utf-8-sig", newline="") as handle:
            for raw in csv.DictReader(handle):
                event_time = datetime.strptime(raw["time"], "%Y-%m-%d %H:%M:%S.%f").replace(
                    tzinfo=LOCAL
                )
                frame_time = event_time.replace(
                    minute=event_time.minute // 15 * 15, second=0, microsecond=0
                )
                summary = expected[frame_time]
                summary["event_count"] += 1
                in_grid = raw["in_grid"] == "1"
                summary["in_grid_count"] += int(in_grid)
                summary["out_of_grid_count"] += int(not in_grid)
                current = float(raw["current_ka"])
                absolute = abs(current)
                summary["all_max_abs_current_ka"] = max(
                    summary["all_max_abs_current_ka"] or 0.0, absolute
                )
                if current > 0:
                    summary["all_positive_count"] += 1
                    if in_grid:
                        summary["positive_count"] += 1
                elif current < 0:
                    summary["all_negative_count"] += 1
                    if in_grid:
                        summary["negative_count"] += 1
                else:
                    summary["all_zero_current_count"] += 1
                    if in_grid:
                        summary["zero_current_count"] += 1
                if in_grid:
                    summary["max_abs_current_ka"] = max(
                        summary["max_abs_current_ka"] or 0.0, absolute
                    )

        start = datetime(2026, 6, 1, tzinfo=LOCAL)
        for day_offset in range(30):
            day_start = start + timedelta(days=day_offset)
            day = day_start.date().isoformat()
            for index in range(96):
                frame_time = day_start + timedelta(minutes=15 * index)
                actual = provider.day_frame(day, index)["summary"]
                expected_summary = expected.get(frame_time, _empty_expected_window())
                for key, value in expected_summary.items():
                    assert actual[key] == value, f"{day} 第 {index} 帧字段 {key} 未对账"
    finally:
        observation_provider.cache_clear()
