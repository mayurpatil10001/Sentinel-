"""
tests/test_server_autostart.py
==============================
SENTINEL_SCHEDULER_AUTOSTART controls whether the API server starts the
scan scheduler at startup (default: true, today's behaviour).
"""
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
import app.scheduler as sched


@pytest.mark.parametrize("value,expected", [
    (None, True), ("true", True), ("1", True), ("yes", True),
    ("false", False), ("0", False), ("no", False), ("OFF", False),
])
def test_autostart_flag(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("SENTINEL_SCHEDULER_AUTOSTART", raising=False)
    else:
        monkeypatch.setenv("SENTINEL_SCHEDULER_AUTOSTART", value)
    assert main_module.scheduler_autostart_enabled() is expected


@pytest.mark.parametrize("value,should_start", [(None, True), ("false", False)])
def test_lifespan_honours_flag(monkeypatch, value, should_start):
    if value is None:
        monkeypatch.delenv("SENTINEL_SCHEDULER_AUTOSTART", raising=False)
    else:
        monkeypatch.setenv("SENTINEL_SCHEDULER_AUTOSTART", value)
    started = []
    monkeypatch.setattr(sched, "start_scheduler", lambda *a, **k: started.append(True))
    monkeypatch.setattr(sched, "stop_scheduler", lambda *a, **k: None)
    with TestClient(main_module.app):
        pass
    assert bool(started) is should_start
