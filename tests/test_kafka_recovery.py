"""Recovery decisions must preserve old topics and avoid false rebuilds."""
import json
import pytest
from realtime import kafka_recovery as recovery


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery, "STATE", tmp_path / "batch.json")
    monkeypatch.setattr(recovery, "owner_check", lambda: None)
    names = list(recovery.topics(recovery.DEFAULT).values())
    monkeypatch.setattr(recovery.flink, "docker", lambda *args: "\n".join(names))
    return names


@pytest.mark.parametrize("key", ["events", "windows", "prediction"])
@pytest.mark.parametrize("case", ["prefix", "empty", "missing"])
def test_expired_inputs_use_fresh_batch(env, monkeypatch, key, case):
    name = recovery.topics(recovery.DEFAULT)[key]
    if case == "missing":
        env.remove(name)
    def offsets(names, when):
        values = dict.fromkeys(names, 0 if when == "earliest" else 10)
        if when == "earliest" and case == "prefix":
            values[name] = 2
        if when == "latest" and case == "empty":
            values[name] = 0
        return values
    monkeypatch.setattr(recovery, "offsets", offsets)
    monkeypatch.setattr(recovery, "build", lambda: {"batch": "atlas-new"})
    assert recovery.ensure_batch() == "atlas-new"
    assert recovery.selected() == "atlas-new"


def test_broker_error_does_not_rebuild(env, monkeypatch):
    def unavailable(names, when):
        raise TimeoutError()
    monkeypatch.setattr(recovery, "offsets", unavailable)
    monkeypatch.setattr(recovery, "build", lambda: pytest.fail("unexpected publication"))
    with pytest.raises(TimeoutError):
        recovery.ensure_batch()
    assert not recovery.STATE.exists()


def test_failed_validation_keeps_previous_selection(env, monkeypatch):
    recovery.STATE.write_text(json.dumps({"batch": "atlas-old"}))
    def fail():
        raise RuntimeError("invalid output")
    monkeypatch.setattr(recovery, "build", fail)
    with pytest.raises(RuntimeError, match="invalid output"):
        recovery.ensure_batch()
    assert recovery.selected() == "atlas-old"


def test_reuse_healthy_batch(env, monkeypatch):
    monkeypatch.setattr(recovery, "offsets", lambda names, when: dict.fromkeys(names, int(when == "latest")))
    monkeypatch.setattr(recovery, "build", lambda: pytest.fail("unexpected publication"))
    assert recovery.ensure_batch() == recovery.DEFAULT
