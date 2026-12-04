"""
tests/test_desktop_phase2c.py
=============================
Phase 2c: parity items from the HTML chrome (IST clock + session state,
last-scan duration, master search with "/", open-alert count in the sidebar,
timed refresh) and the packaging files.
"""
import ast
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import pytz

ROOT = Path(__file__).resolve().parent.parent
IST = pytz.timezone("Asia/Kolkata")


# ── packaging (no Qt needed) ─────────────────────────────────────────────────

def test_pyinstaller_spec_is_valid_and_excludes_webengine():
    spec = (ROOT / "packaging" / "nirikshak.spec").read_text(encoding="utf-8")
    ast.parse(spec)
    assert "QtWebEngine" in spec and "excludes" in spec          # listed only as excluded
    assert 'name="Nirikshak"' in spec and "console=False" in spec
    assert "nirikshak.ico" in spec
    # adapters are loaded by name from config/profiles → must be bundled explicitly (missed once in Phase F)
    assert 'collect_submodules("app.platform")' in spec and '"config" / "*.yaml"' in spec and '"scipy", "statsmodels",' in spec
    assert "resources\" / \"fonts" in spec and "resources\" / \"icons" in spec
    for rel in ("backtest/REPORT.md", "desktop/resources/fonts/Inter-Variable.ttf", "desktop/resources/nirikshak.ico",
                "desktop/resources/nirikshak.png", "desktop/__main__.py"):
        assert (ROOT / rel).exists(), rel


def test_build_script_and_requirements():
    bat = (ROOT / "build_desktop.bat").read_text(encoding="utf-8")
    assert r"packaging\nirikshak.spec" in bat and "requirements-build.txt" in bat
    assert "pyinstaller" in (ROOT / "requirements-build.txt").read_text(encoding="utf-8").lower()
    desk = (ROOT / "requirements-desktop.txt").read_text(encoding="utf-8")
    assert "PySide6-Essentials" in desk
    assert not any(line.strip().startswith("PySide6>") or line.strip().startswith("PySide6=")
                   for line in desk.splitlines())


def test_desktop_never_imports_webengine():
    for py in (ROOT / "desktop").rglob("*.py"):
        assert "QtWebEngine" not in py.read_text(encoding="utf-8"), py


# ── Qt parts ──────────────────────────────────────────────────────────────────

import importlib.util  # noqa: E402

pytestmark_qt = pytest.mark.skipif(
    importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pytestqt") is None,
    reason="PySide6 / pytest-qt not installed (requirements-desktop.txt)",
)


@pytestmark_qt
def test_session_text():
    from desktop.widgets.status_bar import session_text

    assert "NSE session open" in session_text(IST.localize(datetime(2026, 11, 23, 10, 0)))   # Monday
    assert "NSE closed" in session_text(IST.localize(datetime(2026, 11, 23, 15, 30)))
    assert "NSE closed" in session_text(IST.localize(datetime(2026, 11, 28, 11, 0)))         # Saturday
    assert session_text(IST.localize(datetime(2026, 11, 23, 9, 15, 7))).startswith("09:15:07 IST")


@pytestmark_qt
def test_describe_scan_uses_real_times():
    from desktop.widgets.status_bar import describe_scan

    s = describe_scan({"started_at": "2026-11-20T04:00:00Z", "finished_at": "2026-11-20T04:00:12.5Z",
                       "mode": "manual", "status": "ok"})
    assert s == "2026-11-20 09:30:12 IST (manual, ok, 12.5s)"


@pytest.fixture
def window(qtbot, memory_db, error_dialogs):
    import desktop.main_window as mw
    from app.db.models import Alert, Instrument, InstrumentType
    from desktop.settings import Settings

    db = memory_db()
    inst = Instrument(id=str(uuid.uuid4()), symbol="RELIANCE", exchange="NSE",
                      instrument_type=InstrumentType.EQUITY, source="live_fyers")
    other = Instrument(id=str(uuid.uuid4()), symbol="TCS", exchange="NSE",
                       instrument_type=InstrumentType.EQUITY, source="live_fyers")
    db.add_all([inst, other])
    db.flush()
    now = datetime(2026, 11, 20, 5)
    alert = Alert(instrument_id=other.id, pattern_type="basis_distortion", severity="high", score=0.7,
                  accounts_involved=[], window_start=now, window_end=now + timedelta(hours=6),
                  event_date=now.date(), explanation="x", status="open", escalated_to_sebi=False,
                  source="live_fyers", detected_at=now)
    db.add(alert)
    db.commit()
    ids = {"inst": inst.id, "alert": alert.id}
    db.close()

    status = {"mode": "live", "open_alerts": 7, "db_path": ":memory:",
              "scheduler": {"running": False, "state": "stopped", "other_process": False,
                            "message": "Scheduler stopped"},
              "last_scan": {"started_at": "2026-11-20T04:00:00Z", "finished_at": "2026-11-20T04:00:03Z",
                            "mode": "eod", "status": "ok"},
              "fyers": {"token_valid": False}}
    w = mw.MainWindow(Settings(), status_fn=lambda: status)
    qtbot.addWidget(w)
    w.show()
    return w, ids


@pytestmark_qt
def test_sidebar_count_scan_duration_and_clock(window, qtbot):
    w, _ = window
    from desktop.widgets.shell import BADGE_ROLE
    qtbot.waitUntil(lambda: w.nav.item(2).data(BADGE_ROLE) == 7)        # badge pill on "Alerts"
    assert w.nav.item(2).text() == "Alerts"
    assert "(eod, ok, 3.0s)" in w.status.scan_label.text()
    assert "NSE" in w.status.clock_label.text() and "IST" in w.status.clock_label.text()


@pytestmark_qt
def test_master_search_instrument_alert_and_fallback(window, qtbot):
    w, ids = window
    w.search.setText("relian")
    w.master_search()
    inst = w.views["instruments"]
    qtbot.waitUntil(lambda: w.stack.currentWidget() is inst and bool(inst.table.selectionModel().selectedRows()))
    assert inst.proxy.source_row(inst.table.selectionModel().selectedRows()[0].row())["id"] == ids["inst"]

    w.search.setText("basis_distortion")
    w.master_search()
    alerts = w.views["alerts"]
    qtbot.waitUntil(lambda: alerts.detail.alert is not None and alerts.detail.alert["id"] == ids["alert"])

    w.search.setText("nothing-matches-this")
    w.master_search()
    qtbot.waitUntil(lambda: alerts.search.text() == "nothing-matches-this")


@pytestmark_qt
def test_slash_focuses_search(window, qtbot):
    from PySide6.QtCore import Qt

    w, _ = window
    w.activateWindow()
    w.nav.setFocus()
    qtbot.keyClick(w, Qt.Key_Slash)
    qtbot.waitUntil(lambda: w.search.hasFocus() or w.focusWidget() is w.search)


@pytestmark_qt
def test_auto_refresh_only_for_opted_in_screens(window, monkeypatch):
    w, _ = window
    calls = []
    monkeypatch.setattr(w.views["home"], "refresh", lambda: calls.append("home"))
    monkeypatch.setattr(w.views["backtest"], "refresh", lambda: calls.append("backtest"))
    w.stack.setCurrentWidget(w.views["home"])
    w._auto_refresh()
    w.stack.setCurrentWidget(w.views["backtest"])
    w._auto_refresh()
    assert calls == ["home"]


# ── alert sound (optional, off by default) ────────────────────────────────────

@pytestmark_qt
@pytest.mark.parametrize("enabled", [False, True])
def test_alert_sound_only_for_a_new_serious_scan_alert(window, monkeypatch, enabled):
    w, _ = window
    w.settings.alert_sound = enabled
    beeps = []
    monkeypatch.setattr(w, "play_alert_sound", lambda: beeps.append(1))
    base = {"mode": "live", "open_alerts": 1, "scheduler": {}, "last_scan": None, "fyers": {}}
    w._seen_serious = "unset"
    w._status_loaded({**base, "newest_serious_alert": "old"})   # first poll: baseline, silent
    w._status_loaded({**base, "newest_serious_alert": "old"})   # unchanged: silent
    w._status_loaded({**base, "newest_serious_alert": "new"})   # a scan made a new one
    assert beeps == ([1] if enabled else [])


def test_alert_sound_default_off_and_service_picks_scan_alerts_only(memory_db):
    from app.db.models import Alert, Instrument, InstrumentType
    from app.services.alerts_service import newest_serious_scan_alert
    from desktop.settings import Settings

    assert Settings().alert_sound is False
    db = memory_db()
    inst = Instrument(id=str(uuid.uuid4()), symbol="X", exchange="NSE", instrument_type=InstrumentType.EQUITY)
    db.add(inst)
    db.flush()
    t = datetime(2026, 11, 20, 5)

    def add(sev, source, minutes):
        a = Alert(instrument_id=inst.id, pattern_type=f"p{minutes}", severity=sev, score=0.8, accounts_involved=[],
                  window_start=t, window_end=t, event_date=t.date(), explanation="x", status="open",
                  escalated_to_sebi=False, source=source, detected_at=t + timedelta(minutes=minutes))
        db.add(a)
        db.commit()
        return a.id

    assert newest_serious_scan_alert(db) is None
    high = add("high", "live_fyers", 1)
    add("medium", "live_fyers", 2)          # not serious
    add("critical", "synthetic_demo", 3)    # not from a scan
    assert newest_serious_scan_alert(db) == high
    crit = add("critical", "eod_history", 4)
    assert newest_serious_scan_alert(db) == crit


# ── HTML dashboard retired ────────────────────────────────────────────────────

def test_html_frontends_removed_and_not_served():
    from fastapi.testclient import TestClient

    from app.main import app

    for gone in ("dashboard/static", "console", "start_dashboard.bat"):
        assert not (ROOT / gone).exists(), gone
    assert (ROOT / "dashboard" / "data").is_dir()  # still read by the System screen
    paths = {getattr(r, "path", "") for r in app.routes}
    assert not any(p.startswith(("/dashboard", "/console")) for p in paths)
    assert TestClient(app).get("/dashboard/").status_code == 404


def test_headless_entry_point_binds_localhost(monkeypatch):
    import runpy

    import uvicorn

    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    monkeypatch.setenv("PORT", "8123")
    runpy.run_path(str(ROOT / "app" / "main.py"), run_name="__main__")
    assert seen == {"host": "127.0.0.1", "port": 8123}
