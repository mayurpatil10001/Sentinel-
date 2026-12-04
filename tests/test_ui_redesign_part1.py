"""
UI redesign Part 1 (NIRIKSHAK_UI_REDESIGN.md §9): every screen opens, empty states show their action button,
Ctrl+K opens the command palette, the Review Queue's keys write verdicts (throw-away DB), and switching screens
stays under 150 ms with demo data (measured times are logged to the test output).
"""
import time
import uuid
from datetime import datetime, timedelta

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

import app.security.access_log  # noqa: E402,F401  (registers evidence_access_log for the test DB)
from app.services import ai_service  # noqa: E402

STATUS = {"mode": "demo", "db_path": "test.db", "last_scan": {}, "open_alerts": 0,
          "scheduler": {"running": False, "state": "stopped", "other_process": False, "message": "Scheduler stopped"},
          "fyers": {"token_valid": False, "token_date": None, "error": None}}


@pytest.fixture
def make(qtbot, memory_db, error_dialogs):
    import desktop.main_window as mw
    from PySide6.QtWidgets import QApplication
    from desktop import theme
    from desktop.settings import Settings
    theme.apply(QApplication.instance())        # measure sizes with the real fonts and stylesheet

    def _make(seed: int = 0, reviewer: str = "test analyst"):
        db = memory_db()
        from app.alerts.manager import create_or_update_alert
        from app.db.models import Instrument, InstrumentType
        for i in range(seed):
            inst = Instrument(id=str(uuid.uuid4()), symbol=f"DEMO{i}", exchange="NSE", source="synthetic_demo",
                              instrument_type=InstrumentType.EQUITY, avg_daily_volume_30d=5e6)
            db.add(inst); db.commit()
            st = datetime(2026, 11, 2 + i, 5)
            create_or_update_alert(db, inst, "volume_spike", 0.6 + 0.05 * i, "high", [], st, st + timedelta(hours=1),
                                   f"DEMO{i}: volume 3.{i}× its baseline, return +2.{i}%.", event_date=st.date(),
                                   source="synthetic_demo")
        db.close()
        w = mw.MainWindow(Settings(mode="demo", reviewer_name=reviewer), status_fn=lambda: STATUS)
        qtbot.addWidget(w)
        w.resize(1366, 768)
        w.show()
        return w
    yield _make
    ai_service.reset_cache()


def _settle(qtbot, ms=300):
    from PySide6.QtCore import QThreadPool
    qtbot.wait(ms)
    QThreadPool.globalInstance().waitForDone(5000)
    qtbot.wait(50)


def test_every_screen_opens_and_switching_is_fast(make, qtbot, error_dialogs, capsys):
    from desktop.views import VIEWS
    w = make(seed=3)
    _settle(qtbot)
    passes = []
    for _ in range(2):           # cold: first show (first layout/polish); warm: what an analyst feels after that
        times = {}
        for key, title, _v in VIEWS:
            t0 = time.perf_counter()
            w.go_to(key)
            w.repaint()            # switch + first paint; data from workers arrives later, by design
            times[key] = (time.perf_counter() - t0) * 1000
            qtbot.wait(1)
            assert w.stack.currentWidget() is w.views[key] and w.topbar.title.text() == title
        _settle(qtbot, 500)
        passes.append(times)
    assert w.width() == 1366, w.width()        # no screen forces the window wider than a 1366 px laptop
    with capsys.disabled():
        for name, t in zip(("cold", "warm"), passes):
            print(f"\nscreen switch {name} (ms): " + ", ".join(f"{k} {v:.0f}" for k, v in t.items()))
    best = {k: min(t[k] for t in passes) for k in passes[0]}      # the better of two: a busy machine adds spikes
    assert {k: v for k, v in best.items() if v >= 150} == {}
    assert error_dialogs == []


def test_empty_states_offer_the_next_action(make, qtbot):
    w = make(seed=0)
    home = w.views["home"]
    qtbot.waitUntil(lambda: home.focus_empty.isVisible(), timeout=10000)
    assert home.focus_empty.button.text() == "Run daily cycle"
    assert home.ai_empty.button.text() == "Open Review Queue"
    w.go_to("review")
    q = w.views["review"]
    qtbot.waitUntil(lambda: q.empty.isVisible() and "Queue empty" in q.empty.text.text(), timeout=10000)
    assert q.empty.button.text() == "Open AI Health"
    q.empty.button.click()
    assert w.stack.currentWidget() is w.views["aihealth"]


def test_ctrl_k_opens_the_command_palette_and_jumps(make, qtbot):
    from PySide6.QtCore import Qt
    w = make(seed=0)
    from PySide6.QtGui import QShortcut
    ctrl_k = next(sc for sc in w.findChildren(QShortcut) if sc.key().toString() == "Ctrl+K")
    ctrl_k.activated.emit()             # offscreen windows aren't active, so a key click can't reach a window shortcut
    qtbot.waitUntil(lambda: getattr(w, "command_palette", None) is not None and w.command_palette.isVisible())
    w.command_palette.input.setText("near-miss")
    assert "Go to Near-misses" in w.command_palette.list.item(0).text()
    qtbot.keyClick(w.command_palette.input, Qt.Key_Return)
    assert w.stack.currentWidget() is w.views["nearmiss"]


def test_review_queue_keys_write_verdicts(make, qtbot, memory_db):
    from PySide6.QtCore import Qt
    from app.db.models import Verdict
    w = make(seed=3)
    w.go_to("review")
    q = w.views["review"]
    qtbot.waitUntil(lambda: q.model.rowCount() == 3 and q.detail.alert is not None, timeout=15000)
    first = q.selected
    assert not q.table.isVisible()                     # 1366 px wide: the case list starts collapsed
    q.list_toggle.setChecked(True)
    q.table.setFocus()
    qtbot.keyClick(q.table, Qt.Key_J)                  # next
    qtbot.waitUntil(lambda: q.selected != first)
    qtbot.keyClick(q.table, Qt.Key_K)                  # previous
    qtbot.waitUntil(lambda: q.selected == first)
    qtbot.keyClick(q.table, Qt.Key_2)                  # false positive
    qtbot.waitUntil(lambda: q.reviewed == 1 and q.model.rowCount() == 2, timeout=15000)
    db = memory_db()
    v = db.query(Verdict).one()
    assert v.alert_id == first and v.label == "false_positive" and v.reviewer == "test analyst"
    db.close()
    _settle(qtbot)


def test_review_queue_shows_the_context_checks(make, qtbot, monkeypatch):
    from app.services import context_service
    checks = [{"key": "news", "label": "Company news", "status": "warn", "text": "A <b>late</b> deal", "source": "NSE"}]
    monkeypatch.setattr(context_service, "context", lambda db, aid: {"checks": checks, "suggestion": "Suggested: x <i>"})
    w = make(seed=1)
    w.go_to("review")
    d = w.views["review"].detail
    qtbot.waitUntil(lambda: d.suggestion.text() == "Suggested: x <i>", timeout=15000)
    assert d.context_card.isVisible() and "A &lt;b&gt;late" in d.context.text() and "⚠️" in d.context.text()
    assert w.views["alerts"].findChild(type(d)).context_card.isHidden()          # the Review Queue only
    _settle(qtbot)
