"""
tests/test_desktop_skeleton.py
==============================
Phase 1 desktop skeleton (PySide6). Skipped cleanly when PySide6 / pytest-qt
are not installed (requirements-desktop.txt), like the broker-SDK tests.

Covers: window opens, nav switches views, a failing worker shows an error
dialog, no ORM objects cross threads, scheduler off by default with a
Start/Stop toggle, LIVE/DEMO badge, "another process" message, settings
never store secrets.
"""
import json
import uuid
from datetime import datetime, timedelta

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

import desktop.main_window as mw  # noqa: E402
from desktop.settings import Settings, load_settings, save_settings  # noqa: E402
from desktop.views import VIEWS  # noqa: E402
from desktop.workers import ensure_detached, run_async, with_session  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated(memory_db, error_dialogs):
    """Every test: in-memory DB (real views load data) and non-blocking error dialogs."""


def _status(mode="live", message="Scheduler stopped", running=False, other=False):
    return {
        "mode": mode,
        "db_path": "C:/tmp/test.db",
        "scheduler": {"running": running, "state": "active" if running else "stopped",
                      "other_process": other, "message": message},
        "last_scan": {"running": False, "last_scan": None},
        "fyers": {"token_valid": False, "token_date": None, "error": None},
    }


@pytest.fixture
def make_window(qtbot):
    def _make(settings=None, status=None, **kw):
        w = mw.MainWindow(settings or Settings(), status_fn=lambda: status or _status(), **kw)
        qtbot.addWidget(w)
        w.show()
        return w
    return _make


# ── window + navigation ───────────────────────────────────────────────────────

def test_window_opens_with_all_sections(make_window, qtbot):
    w = make_window()
    assert w.isVisible()
    assert w.nav.count() == len(VIEWS) == 22
    assert [w.nav.item(i).text() for i in range(len(VIEWS))] == [t for _, t, _ in VIEWS]
    qtbot.waitUntil(lambda: "Scheduler stopped" in w.status.scheduler_label.text())
    assert "C:/tmp/test.db" in w.status.db_label.text()


def test_nav_switches_views(make_window):
    w = make_window()
    for i, (key, _title, _desc) in enumerate(VIEWS):
        w.nav.setCurrentRow(i)
        assert w.stack.currentIndex() == i
        assert w.stack.currentWidget().objectName() == f"view_{key}"


# ── workers ───────────────────────────────────────────────────────────────────

def test_a_closed_window_shows_no_error_dialog(make_window, error_dialogs):
    """A worker that fails during shutdown used to open a dialog on the dying window (heap corruption)."""
    w = make_window()
    w.close()
    w.show_error("too late")
    assert error_dialogs == []


def test_failing_worker_shows_error_dialog(make_window, qtbot, error_dialogs):
    shown = error_dialogs
    w = make_window()
    w.run_task(lambda: 1 / 0)
    qtbot.waitUntil(lambda: bool(shown))
    assert "division by zero" in shown[0]
    assert w.isVisible()  # did not crash


def test_worker_returning_orm_row_is_rejected(make_window, qtbot, error_dialogs):
    from app.db.models import Alert

    shown = error_dialogs
    w = make_window()
    w.run_task(lambda: {"rows": [Alert(id="x")]})
    qtbot.waitUntil(lambda: bool(shown))
    assert "database object" in shown[0]


def test_ensure_detached():
    from app.db.models import Alert
    from app.schemas.schemas import InstrumentOut

    ensure_detached({"a": [1, "x", {"b": None}]})
    ensure_detached(InstrumentOut(id="1", symbol="X", exchange="NSE", instrument_type="equity"))
    with pytest.raises(TypeError):
        ensure_detached([{"nested": Alert(id="x")}])


def test_db_worker_hands_ui_plain_schemas_after_session_closes(qtbot, monkeypatch):
    import app.db.session as session_mod
    from app.db.models import Alert, Base, Instrument, InstrumentType
    from app.schemas.schemas import AlertOut
    from app.services import alerts_service

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    db = factory()
    inst = Instrument(id=str(uuid.uuid4()), symbol="TESTCO", exchange="NSE",
                      instrument_type=InstrumentType.EQUITY)
    now = datetime(2026, 11, 20, 5, 0)
    db.add(inst)
    db.add(Alert(instrument_id=inst.id, pattern_type="volume_spike", severity="high", score=0.8,
                 accounts_involved=[], window_start=now, window_end=now + timedelta(hours=1),
                 event_date=now.date(), explanation="x", status="open", escalated_to_sebi=False,
                 source="live_fyers"))
    db.commit()
    db.close()
    monkeypatch.setattr(session_mod, "SessionLocal", factory)

    got = []
    run_async(with_session(alerts_service.list_all_alerts), on_result=got.append)
    qtbot.waitUntil(lambda: bool(got))
    rows = got[0]
    assert all(isinstance(r, AlertOut) for r in rows)
    # The session is closed; reading the results must still work (no lazy loads).
    assert rows[0].instrument_symbol == "TESTCO"


# ── scheduler: off by default, toggle, status messages ───────────────────────

def test_scheduler_off_by_default_and_not_autostarted(monkeypatch):
    import app.scheduler as sched
    from desktop.app import maybe_autostart

    calls = []
    monkeypatch.setattr(sched, "start_scheduler", lambda **kw: calls.append(kw))
    assert Settings().auto_start_scheduler is False
    assert maybe_autostart(Settings()) is False
    assert calls == []
    assert maybe_autostart(Settings(auto_start_scheduler=True, scan_interval_minutes=7)) is True
    assert calls == [{"interval_minutes": 7}]


def test_status_bar_toggle_starts_and_stops(make_window, qtbot):
    started, stopped = [], []
    w = make_window(settings=Settings(scan_interval_minutes=9),
                    start_fn=started.append, stop_fn=lambda: stopped.append(True))
    qtbot.waitUntil(lambda: w.status.scheduler_button.text() == "Scheduler ■")      # top-bar chip: stopped
    w.status.scheduler_button.click()
    qtbot.waitUntil(lambda: started == [9])
    w.status.scheduler_button.setChecked(True)
    w.status.scheduler_button.click()  # now unchecks → stop
    qtbot.waitUntil(lambda: stopped == [True])


def test_live_and_demo_badge(make_window, qtbot):
    live = make_window(status=_status(mode="live"))
    qtbot.waitUntil(lambda: live.status.mode_label.text() == "LIVE")
    demo = make_window(settings=Settings(mode="demo"), status=_status(mode="demo"))
    qtbot.waitUntil(lambda: demo.status.mode_label.text() == "DEMO")


def test_other_process_message_shown(make_window, qtbot):
    w = make_window(status=_status(message="Scheduler running in another process", other=True))
    qtbot.waitUntil(lambda: "Scheduler running in another process" in w.status.scheduler_label.text())


def test_status_bar_shows_real_scheduler_state(qtbot):
    import app.scheduler as sched
    from desktop.status import collect_status

    assert collect_status()["scheduler"]["state"] == "stopped"
    try:
        sched.start_scheduler(interval_minutes=5)
        st = ensure_detached(collect_status())
        assert st["scheduler"]["state"] == "active"
        w = mw.MainWindow(Settings(), status_fn=collect_status)
        qtbot.addWidget(w)
        qtbot.waitUntil(lambda: "Scheduler running" in w.status.scheduler_label.text())
        assert w.status.scheduler_button.text() == "Scheduler ▶"
    finally:
        sched.stop_scheduler()


# ── settings never hold secrets ───────────────────────────────────────────────

def test_settings_round_trip_drops_unknown_keys(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"mode": "demo", "fyers_secret_id": "SHOULD-NOT-SURVIVE"}))
    s = load_settings(path)
    assert s.mode == "demo"
    save_settings(s, path)
    text = path.read_text()
    assert "secret" not in text.lower()
    assert "SHOULD-NOT-SURVIVE" not in text
    assert json.loads(text)["auto_start_scheduler"] is False


def test_data_provider_choice_round_trips_and_applies(tmp_path, monkeypatch, qtbot):
    from desktop.settings import apply_to_environment
    from desktop.settings_dialog import SettingsDialog
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"data_provider": "kite"}))
    assert load_settings(path).data_provider == "fyers"                  # unknown → the default
    dlg = SettingsDialog(Settings(data_provider="upstox"))
    qtbot.addWidget(dlg)
    assert dlg.provider.currentData() == "upstox"
    dlg.provider.setCurrentIndex(dlg.provider.findData("fyers"))
    s = dlg.result_settings()
    assert s.data_provider == "fyers"
    s.data_provider = "upstox"
    save_settings(s, path)
    assert load_settings(path).data_provider == "upstox" and "token" not in path.read_text().lower()
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("SENTINEL_MODE", "live")
    apply_to_environment(load_settings(path))
    import os
    assert os.environ["NIRIKSHAK_DATA_PROVIDER"] == "upstox"


def test_apply_to_environment_never_reaches_the_real_ai_folder(tmp_path, monkeypatch):
    """Regression (2026-12-06): it used to leak %APPDATA%'s AI folder into the tests that ran after it."""
    from app.platform import profile
    from desktop.settings import APP_DIR, apply_to_environment
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("SENTINEL_MODE", "live")
    apply_to_environment(Settings())
    import os
    assert os.environ["NIRIKSHAK_AI_DIR"] == "" and str(APP_DIR) not in str(profile.build_platform().ai_dir)
