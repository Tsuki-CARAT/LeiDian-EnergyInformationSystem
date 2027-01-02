"""Checks for bounded monthly exports without touching a real Kafka cluster."""
from datetime import timedelta

import pytest

from realtime import kafka_month as month


def test_midnight_and_invalid_day():
    a, b = month.bounds("2026-06-30")
    assert a.utcoffset() == timedelta(hours=8)
    assert b.isoformat() == "2026-07-01T00:00:00+08:00"
    for invalid in ("2026-06-31", "2026-05-31", "../2026-06-01"):
        with pytest.raises(ValueError):
            month.bounds(invalid)


def test_corrupt_export_rejected_before_assembly(tmp_path, monkeypatch):
    monkeypatch.setattr(month, "STORE", tmp_path)
    batch = "atlas-june-" + "a"*32
    day = month.DAYS[0]
    (tmp_path / batch).mkdir()
    (tmp_path / batch / (day + ".events.gz")).write_bytes(b"changed")
    with pytest.raises(ValueError, match="缓存损坏"):
        month.read_day(dict(batch=batch, days={day: {"events_sha256": "bad"}}), day)


def test_truncated_topic_and_incomplete_checks(monkeypatch):
    info = dict(topics=month.recovery.topics("atlas-june-x"), events_offset=6,
                windows_offset=9, prediction_offset=1)
    monkeypatch.setattr(month.flink, "docker", lambda *args: "\n".join(info["topics"].values()))
    monkeypatch.setattr(month.recovery, "offsets", lambda names, when:
                        dict.fromkeys(names, 0 if when == "earliest" else 1))
    assert not month.topics_match(info)
    monkeypatch.setattr(month.recovery, "offsets", lambda *args: {})
    with pytest.raises(RuntimeError, match="位点"):
        month.topics_match(info)


@pytest.mark.parametrize("cache,topics", [(True, True), (False, True), (True, False)])
def test_reuse_or_rebuild(monkeypatch, cache, topics):
    monkeypatch.setattr(month.recovery, "owner_check", lambda: None)
    monkeypatch.setattr(month.producer, "verify_source", lambda: "sha")
    monkeypatch.setattr(month.producer, "load_prediction_frame", lambda: None)
    monkeypatch.setattr(month, "current", lambda: dict(source_sha256="sha", batch="old"))
    monkeypatch.setattr(month, "intact", lambda info: cache)
    monkeypatch.setattr(month, "topics_match", lambda info: topics)
    monkeypatch.setattr(month.flink, "JAR", month.ROOT / "start-kafka.cmd")
    calls = []
    monkeypatch.setattr(month, "publish", lambda: calls.append("publish"))
    monkeypatch.setattr(month, "finalize", lambda info: dict(batch="new"))
    assert month.ensure_month() == ("old" if cache and topics else "new")
    assert len(calls) == int(not (cache and topics))
