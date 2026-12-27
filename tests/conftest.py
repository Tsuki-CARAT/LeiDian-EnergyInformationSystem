"""Never allow a developer's opt-in model settings to trigger network calls in ordinary tests."""

import pytest


@pytest.fixture(autouse=True)
def offline_by_default(monkeypatch):
    monkeypatch.setenv("LIGHTNING_AGENT_PLANNER", "rule")
    monkeypatch.delenv("LIGHTNING_FORECAST_DIR", raising=False)
