"""
Build-prompt Phase 7 acceptance, in the desktop app with demo (SYNTHETIC) data: review 40 alerts in the
Review Queue, see the AI become active for the pattern, approve a threshold proposal, roll back to an
earlier version and see the predictions revert.
"""
import uuid
from datetime import date, datetime, timedelta

import numpy as np
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from app.alerts.manager import create_or_update_alert  # noqa: E402
from app.db.models import Instrument, InstrumentType  # noqa: E402
from app.detection import threshold_registry as registry  # noqa: E402
from app.services import ai_service  # noqa: E402

pytestmark = pytest.mark.slow


@pytest.fixture
def demo(memory_db):
    """41 synthetic_demo volume-spike alerts (one stays unreviewed); 'truth' = higher rule score, 10 confirmed."""
    db = memory_db()
    rng = np.random.default_rng(0)
    truth, ids = {}, []
    for i in range(41):
        inst = Instrument(id=str(uuid.uuid4()), symbol=f"DEMO{i:02d}", exchange="NSE", source="synthetic_demo",
                          instrument_type=InstrumentType.EQUITY, avg_daily_volume_30d=5e6, avg_order_size_30d=500,
                          avg_daily_turnover_30d=5e8)
        db.add(inst); db.commit()
        y = int(i % 4 == 0)
        score = float(np.clip((0.85 if y else 0.5) + rng.normal(0, 0.03), 0.41, 0.95))
        d = date(2026, 1, 1) + timedelta(days=i)
        start = datetime(d.year, d.month, d.day, 5)
        a, _ = create_or_update_alert(db, inst, "volume_spike", score, "high" if y else "medium", [], start,
                                      start + timedelta(hours=1), "synthetic volume spike", event_date=d,
                                      source="synthetic_demo")
        truth[a.id] = "confirmed_manipulation" if y else "false_positive"
        ids.append(a.id)
    db.close()
    yield memory_db, truth, ids[-1]
    ai_service.reset_cache()
    registry.set_adapted({})


def test_review_40_activate_approve_rollback_revert(qtbot, demo, error_dialogs):
    import desktop.main_window as mw
    from desktop.settings import Settings

    factory, truth, extra = demo
    w = mw.MainWindow(Settings(mode="demo", reviewer_name="test analyst"),
                      status_fn=lambda: {"mode": "demo", "db_path": ":memory:", "last_scan": {},
                                         "scheduler": {"running": False, "state": "stopped", "other_process": False,
                                                       "message": "Scheduler stopped"},
                                         "fyers": {"token_valid": False, "token_date": None, "error": None}})
    qtbot.addWidget(w)
    w.show()
    w.go_to("review")
    q = w.views["review"]
    qtbot.waitUntil(lambda: q.model.rowCount() == 41 and q.selected is not None, timeout=20000)
    assert "Trained on synthetic/demo" not in q.banner.text() or not q.banner.isVisible()

    def extra_label():
        rows = [q.model.row(i) for i in range(q.model.rowCount())]
        return next(r["ai"] for r in rows if r["id"] == extra)

    saved = None
    for n in range(40):
        target = q.selected if q.selected != extra else q.proxy.source_row(1)["id"]
        if target != q.selected:
            q.table.selectRow(1)
            qtbot.waitUntil(lambda: q.selected == target, timeout=10000)
        q.write_verdict(truth[target])
        qtbot.waitUntil(lambda: q.reviewed == n + 1 and q.model.rowCount() == 40 - n and q.selected is not None,
                        timeout=20000)
        if n + 1 == 30:
            db = factory()
            saved = (ai_service.current_version(db), extra_label())
            db.close()
    assert not error_dialogs
    assert q.model.rowCount() == 1 and q.model.row(0)["id"] == extra
    active_label = extra_label()
    assert "%" in active_label and "n=40" in active_label          # AI active for volume_spike
    assert q.banner.isVisible() and "Trained on synthetic/demo verdicts" in q.banner.text()

    w.go_to("aihealth")
    h = w.views["aihealth"]
    qtbot.waitUntil(lambda: h.model.rowCount() >= 1, timeout=10000)
    row = next(h.model.row(i) for i in range(h.model.rowCount()) if h.model.row(i)["pattern"] == "volume_spike")
    assert row["active"] == "active" and row["window"] == 40 and h.banner.isVisible()

    # threshold proposal (precision of these alerts is low) → approve
    w.go_to("thresholds")
    t = w.views["thresholds"]
    qtbot.waitUntil(lambda: t.model.rowCount() == 1, timeout=10000)
    assert t.model.row(0)["direction"] == "raise"
    t.confirm = lambda *a: True
    t.table.selectRow(0)
    t.approve()
    qtbot.waitUntil(lambda: t.model.rowCount() == 0, timeout=10000)
    assert registry.get("volume_spike_medium_x", "mid|equity") == pytest.approx(3.3)
    assert any("adapted from" in t.o_model.row(i)["basis"] for i in range(t.o_model.rowCount()))

    # roll back to the version after 30 reviews → the extra alert's prediction reverts
    w.go_to("aiknowledge")
    k = w.views["aiknowledge"]
    qtbot.waitUntil(lambda: k.model.rowCount() > 40, timeout=10000)
    idx = next(i for i in range(k.model.rowCount()) if k.model.row(i)["version"] == saved[0])
    k.table.selectRow(k.proxy.mapFromSource(k.model.index(idx, 0)).row())
    k.confirm = lambda *a: True
    k.rollback()
    qtbot.waitUntil(lambda: k.model.rowCount() > 0 and k.model.row(0)["event_type"] == "rollback", timeout=10000)
    w.go_to("review")
    qtbot.waitUntil(lambda: q.model.rowCount() == 1 and extra_label() == saved[1], timeout=20000)
    assert saved[1] != active_label
    assert registry.get("volume_spike_medium_x", "mid|equity") == 3.0     # scope 'all': thresholds too
    assert not error_dialogs
