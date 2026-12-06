from datetime import date

import pytest

from fitpilot import demo
from fitpilot.store import Store


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Every test gets its own FITPILOT_HOME, so nothing touches real data."""
    monkeypatch.setenv("FITPILOT_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FITPILOT_UNITS", "imperial")
    monkeypatch.delenv("FITPILOT_SOURCE_PRIORITY", raising=False)
    return tmp_path / "home"


@pytest.fixture
def store(isolated_home):
    s = Store()
    yield s
    s.close()


@pytest.fixture
def demo_store(store):
    demo.load(store, days=365, end=date(2026, 11, 30), seed=7)
    return store
