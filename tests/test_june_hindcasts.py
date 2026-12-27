"""Integration checks for the optional local June publication (never commit the data)."""

from pathlib import Path

import pytest

from agent import forecast_verification, local_forecasts, monthly
from agent.data_provider import DataError

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "results/forecast_history/june-2026"


@pytest.fixture
def publication(monkeypatch):
    if not (DATA / monthly.MANIFEST).is_file():
        pytest.skip("Local June hindcasts not published")
    monkeypatch.setenv("LIGHTNING_FORECAST_DIR", str(DATA))
    monkeypatch.setenv("LIGHTNING_DATA_DIR", str(ROOT / "02_原始数据"))
    monkeypatch.setenv("LIGHTNING_DATA_SOURCE", "local")
    return DATA


def test_june_coverage(publication):
    ranges, errors = local_forecasts.coverage()
    assert not errors and len(ranges) == 34
    assert all(
        r["start"] == "2026-06-01T06:00:00+08:00"
        and r["frames"] == 2856
        and r["end_exclusive"] == "2026-07-01T00:00:00+08:00"
        for r in ranges
    )
    with pytest.raises(DataError):
        local_forecasts.dashboard("2026-06-01T05:45:00+08:00", dict(product="1h_24", head=1))


@pytest.mark.parametrize(
    "stamp,product,head,events",
    [
        ("01T06:00", "1h_24", 1, 1),
        ("23T19:15", "1h_24", 1, 49),
        ("30T23:00", "1h_3h", 1, 2),
        ("30T23:15", "1h_3h", 1, None),
        ("30T23:45", "3h_8", 8, None),
    ],
)
def test_june_window(publication, stamp, product, head, events):
    time = "2026-06-" + stamp + ":00+08:00"
    selection = dict(product=product, head=head)
    payload = local_forecasts.dashboard(time, selection)
    meta = payload["meta"]
    assert meta["frame_time"] == time and meta["is_mock"] is False and meta["hindcast"]
    assert len(payload["rank"]) == 10
    assert meta["verification_available"] == (events is not None)
    verify = forecast_verification.verify_window
    with pytest.raises(DataError):
        verify(time, selection, "0" * 64)
    if events is None:
        with pytest.raises(DataError, match="实况范围"):
            verify(time, selection, meta["sidecar_sha256"])
        return
    audit = verify(time, selection, meta["sidecar_sha256"])
    assert len(audit["lightning_points"]) == events == sum(map(sum, audit["actual_count"]))
    assert sum(audit["metrics"][k] for k in ["tp", "fp", "fn", "tn"]) == 4615
