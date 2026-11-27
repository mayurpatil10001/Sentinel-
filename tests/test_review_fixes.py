"""
tests/test_review_fixes.py
==========================
Regression tests for three bugs found in code review:

  1. create_or_update_alert crashed with IntegrityError when a pattern
     re-fired on a trading day that already had an alert row (closed, or
     detected more than DEDUP_WINDOW_HOURS ago), and never reported
     "updated_score" on the event_date path.
  2. /api/reports/watch/html interpolated alert fields into HTML unescaped
     (stored XSS via analyst notes appended to the explanation).
  3. The scheduler ran the blocking scan directly on the event loop (now a
     thread-based BackgroundScheduler whose jobs open their own sessions).
"""
import threading
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.alerts.manager import DEDUP_WINDOW_HOURS, create_or_update_alert
from app.db.models import Alert, Base, Instrument, InstrumentType


@pytest.fixture
def db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def instrument(db):
    instr = Instrument(
        id=str(uuid.uuid4()),
        symbol="TESTCO",
        exchange="NSE",
        instrument_type=InstrumentType.EQUITY,
    )
    db.add(instr)
    db.commit()
    return instr


WS = datetime(2026, 11, 20, 4, 0)  # 09:30 IST
WE = WS + timedelta(minutes=15)


# ── 1. Alert manager ──────────────────────────────────────────────────────────

class TestSameDayRefire:

    def test_refire_after_close_does_not_crash(self, db, instrument):
        first, _ = create_or_update_alert(
            db, instrument, "spoofing_layering", 0.6, "medium", ["A1"], WS, WE, "first",
        )
        first.status = "closed"
        db.commit()

        again, action = create_or_update_alert(
            db, instrument, "spoofing_layering", 0.6, "medium", ["A1"],
            WS + timedelta(hours=1), WE + timedelta(hours=1), "again",
        )

        assert again.id == first.id
        assert action == "deduplicated"
        assert again.occurrences == 2
        assert db.query(Alert).count() == 1

    def test_refire_after_dedup_window_does_not_crash(self, db, instrument):
        first, _ = create_or_update_alert(
            db, instrument, "spoofing_layering", 0.6, "medium", ["A1"], WS, WE, "first",
        )
        first.detected_at = datetime.utcnow() - timedelta(hours=DEDUP_WINDOW_HOURS + 1)
        db.commit()

        again, action = create_or_update_alert(
            db, instrument, "spoofing_layering", 0.8, "high", ["A1"],
            WS + timedelta(hours=2), WE + timedelta(hours=2), "stronger",
        )

        assert again.id == first.id
        assert action == "updated_score"
        assert again.score == 0.8
        assert db.query(Alert).count() == 1

    def test_event_date_path_reports_updated_score(self, db, instrument):
        day = date(2026, 11, 20)
        create_or_update_alert(
            db, instrument, "volume_spike", 0.5, "medium", [], WS, WE, "x", event_date=day,
        )
        alert, action = create_or_update_alert(
            db, instrument, "volume_spike", 0.9, "critical", [], WS, WE, "x", event_date=day,
        )
        assert action == "updated_score"
        assert alert.score == 0.9

    def test_event_date_path_lower_score_is_deduplicated(self, db, instrument):
        day = date(2026, 11, 20)
        create_or_update_alert(
            db, instrument, "volume_spike", 0.9, "critical", [], WS, WE, "x", event_date=day,
        )
        alert, action = create_or_update_alert(
            db, instrument, "volume_spike", 0.5, "medium", [], WS, WE, "x", event_date=day,
        )
        assert action == "deduplicated"
        assert alert.score == 0.9

    def test_different_day_still_creates_new_alert(self, db, instrument):
        create_or_update_alert(
            db, instrument, "spoofing_layering", 0.6, "medium", [], WS, WE, "d1",
        ).__getitem__(0).status = "closed"
        db.commit()
        nxt = WS + timedelta(days=1)
        _, action = create_or_update_alert(
            db, instrument, "spoofing_layering", 0.6, "medium", [], nxt, nxt + timedelta(minutes=15), "d2",
        )
        assert action == "created"
        assert db.query(Alert).count() == 2


# ── 2. Watch report HTML escaping ─────────────────────────────────────────────

def test_watch_report_html_escapes_alert_fields(db, instrument, monkeypatch):
    import app.services.reports_service as reports
    from app.db.session import get_db
    from app.main import app

    payload = '<script>alert("x")</script>'
    now = datetime(2026, 11, 7, 10, 0, tzinfo=timezone.utc)
    db.add(Alert(
        instrument_id=instrument.id, pattern_type="volume_spike", severity="high",
        score=0.8, accounts_involved=[], window_start=now,
        window_end=now + timedelta(hours=6), event_date=date(2026, 11, 7),
        explanation=f"note {payload}", status="open", escalated_to_sebi=False,
        source="live_fyers", occurrences=1, last_seen_at=now, detected_at=now,
    ))
    db.commit()

    monkeypatch.setattr(reports, "_ist_today", lambda: date(2026, 11, 7))
    app.dependency_overrides[get_db] = lambda: db
    try:
        resp = TestClient(app).get("/api/reports/watch/html?days=3")
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert resp.status_code == 200
    assert payload not in resp.text
    assert "&lt;script&gt;" in resp.text


# ── 3. Scheduler work never blocks a server/UI thread ────────────────────────
# The scheduler is now a BackgroundScheduler (its own threads). The scan job
# opens and closes its own DB session in the thread that runs it.

def test_do_scan_opens_and_closes_its_own_session(monkeypatch):
    import app.scheduler as scheduler

    seen = {}

    class FakeSession:
        def __init__(self):
            seen["session_thread"] = threading.get_ident()
            seen["closed"] = False

        def close(self):
            seen["closed"] = True

    def blocking_scan(db, mode):
        seen["scan_thread"] = threading.get_ident()
        seen["db"] = db

    monkeypatch.setattr(scheduler, "SessionLocal", FakeSession)
    monkeypatch.setattr(scheduler, "_do_scan_blocking", blocking_scan)

    worker = threading.Thread(target=scheduler._do_scan, args=("intraday",))
    worker.start()
    worker.join(5)

    assert isinstance(seen["db"], FakeSession)
    assert seen["session_thread"] == seen["scan_thread"] == worker.ident
    assert seen["closed"] is True


def test_scheduler_is_thread_based():
    from apscheduler.schedulers.background import BackgroundScheduler
    import app.scheduler as scheduler

    assert scheduler.BackgroundScheduler is BackgroundScheduler
    assert not hasattr(scheduler, "AsyncIOScheduler")
