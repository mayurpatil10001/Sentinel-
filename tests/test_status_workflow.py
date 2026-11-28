"""
tests/test_status_workflow.py
=============================
Alert lifecycle rules (console workflow + reopen), the alert_status_events
audit trail, the migration of old [ESCALATION NOTE] lines out of
explanation, and synthetic labelling of detector-run alerts.
"""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.db.session as session_mod
from app.alerts.manager import CLOSE_OUTCOMES, TRANSITIONS, escalate_alert
from app.db.models import Alert, AlertStatusEvent, Base, Instrument, InstrumentType
from app.db.session import init_db

REASON = "Reviewed the order logs for this window"
NOW = datetime(2026, 11, 20, 5, 0)


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


def _alert(db, status="open"):
    inst = Instrument(id=str(uuid.uuid4()), symbol=f"S{uuid.uuid4().hex[:4]}", exchange="NSE",
                      instrument_type=InstrumentType.EQUITY)
    a = Alert(instrument_id=inst.id, pattern_type="volume_spike", severity="high", score=0.7, accounts_involved=[],
              window_start=NOW, window_end=NOW + timedelta(hours=6), event_date=NOW.date(),
              explanation="[TIER 2] 12x volume", status=status, escalated_to_sebi=False, source="live_fyers")
    db.add_all([inst, a])
    db.commit()
    return a


ALL = ("open", "investigating", "escalated", "closed")


@pytest.mark.parametrize("src", ALL)
@pytest.mark.parametrize("dst", ALL)
def test_transition_matrix(db, src, dst):
    a = _alert(db, status=src)
    outcome = "inconclusive" if dst == "closed" else None
    if dst in TRANSITIONS[src]:
        escalate_alert(db, a, dst, notes=REASON, actor="t", outcome=outcome)
        assert a.status == dst
    else:
        with pytest.raises(ValueError, match="Cannot move"):
            escalate_alert(db, a, dst, notes=REASON, actor="t", outcome=outcome)
        assert a.status == src


def test_allowed_moves_are_exactly_the_agreed_ones():
    assert TRANSITIONS == {"open": ("investigating", "closed"), "investigating": ("escalated", "closed"),
                           "escalated": ("closed",), "closed": ("open",)}


@pytest.mark.parametrize("reason", ["", "short", "   nineteen chars!!  "])
def test_reason_of_20_chars_required(db, reason):
    a = _alert(db)
    with pytest.raises(ValueError, match="at least 20"):
        escalate_alert(db, a, "investigating", notes=reason)
    assert a.status == "open" and db.query(AlertStatusEvent).count() == 0


def test_close_requires_valid_outcome_and_only_close_takes_one(db):
    a = _alert(db)
    with pytest.raises(ValueError, match="requires an outcome"):
        escalate_alert(db, a, "closed", notes=REASON)
    with pytest.raises(ValueError, match="requires an outcome"):
        escalate_alert(db, a, "closed", notes=REASON, outcome="guilty")
    with pytest.raises(ValueError, match="only recorded when closing"):
        escalate_alert(db, a, "investigating", notes=REASON, outcome="false_positive")
    for o in CLOSE_OUTCOMES:
        b = _alert(db)
        escalate_alert(db, b, "closed", notes=REASON, outcome=o)
        assert db.query(AlertStatusEvent).filter_by(alert_id=b.id).one().outcome == o


def test_full_lifecycle_writes_events_and_leaves_explanation_alone(db):
    a = _alert(db)
    escalate_alert(db, a, "investigating", notes=REASON, actor="analyst A")
    escalate_alert(db, a, "escalated", notes=REASON + " and submitted", actor="analyst A")
    escalate_alert(db, a, "closed", notes="SEBI order confirmed the scheme", actor="analyst B",
                   outcome="confirmed_manipulation")
    escalate_alert(db, a, "open", notes="New trading data arrived for review", actor="analyst B")
    events = db.query(AlertStatusEvent).filter_by(alert_id=a.id).order_by(AlertStatusEvent.created_at).all()
    assert [(e.from_status, e.to_status, e.outcome, e.actor) for e in events] == [
        ("open", "investigating", None, "analyst A"),
        ("investigating", "escalated", None, "analyst A"),
        ("escalated", "closed", "confirmed_manipulation", "analyst B"),
        ("closed", "open", None, "analyst B"),
    ]
    assert a.explanation == "[TIER 2] 12x volume"
    assert a.escalated_to_sebi is True and a.status == "open"


# ── migration: old notes move out of explanation ──────────────────────────────

def test_legacy_notes_moved_out_once(tmp_path, monkeypatch):
    log = tmp_path / "migration_audit.log"
    monkeypatch.setattr(session_mod, "_MIGRATION_AUDIT_LOG", log)
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    aid = _alert(s, status="closed").id
    s.execute(text("UPDATE alerts SET explanation = :e WHERE id = :id"), {
        "e": "[TIER 2] 12x volume\n[ESCALATION NOTE] checked\n[ESCALATION NOTE] SEBI SAR draft generated: X1",
        "id": aid})
    s.commit()
    s.close()

    init_db(engine)
    init_db(engine)   # idempotent

    s = sessionmaker(bind=engine)()
    assert s.get(Alert, aid).explanation == "[TIER 2] 12x volume"
    notes = s.query(AlertStatusEvent).filter_by(alert_id=aid).order_by(AlertStatusEvent.reason).all()
    assert [(n.kind, n.reason, n.from_status) for n in notes] == [
        ("legacy_note", "SEBI SAR draft generated: X1", None), ("legacy_note", "checked", None)]
    assert log.read_text(encoding="utf-8").count("escalation_notes_moved") == 1
    s.close()


# ── services / API ────────────────────────────────────────────────────────────

def test_service_errors_are_invalid_input(db):
    from app.services import alerts_service
    from app.services.errors import InvalidInput

    a = _alert(db)
    with pytest.raises(InvalidInput, match="requires an outcome"):
        alerts_service.update_status(db, a.id, "closed", notes=REASON)
    out = alerts_service.update_status(db, a.id, "closed", notes=REASON, outcome="false_positive", actor="x")
    assert out.status == "closed"
    hist = alerts_service.list_status_events(db, a.id)
    assert hist[0]["outcome"] == "false_positive" and hist[0]["actor"] == "x"


def test_api_patch_requires_outcome_to_close(db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.db.session import get_db
    from app.main import app

    monkeypatch.setenv("SENTINEL_API_KEY", "k")
    a = _alert(db)
    app.dependency_overrides[get_db] = lambda: db
    try:
        c = TestClient(app)
        h = {"X-API-Key": "k"}
        bad = c.patch(f"/api/alerts/{a.id}/status", headers=h, json={"new_status": "closed", "notes": REASON})
        ok = c.patch(f"/api/alerts/{a.id}/status", headers=h,
                     json={"new_status": "closed", "notes": REASON, "outcome": "inconclusive"})
        hist = c.get(f"/api/alerts/{a.id}/status-events")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert bad.status_code == 422 and "outcome" in bad.json()["detail"]
    assert ok.status_code == 200 and ok.json()["status"] == "closed"
    assert hist.json()[0]["actor"] == "api" and hist.json()[0]["outcome"] == "inconclusive"


def test_detector_run_alerts_are_labelled_synthetic(db):
    import random

    from app.services import alerts_service
    from demo.generate_synthetic_orderflow import generate_demo_dataset

    random.seed(1)
    inst, orders = generate_demo_dataset()
    db.add(inst)
    db.flush()  # assigns inst.id
    for o in orders:
        o.instrument_id = inst.id
    db.add_all(orders)
    db.commit()
    out = alerts_service.run_spoofing(db, inst.id, 15)
    assert out and all(a.source == "synthetic_demo" and a.is_sample_data for a in out)
