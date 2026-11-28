"""
tests/test_sar_endpoint.py
==========================
POST /api/alerts/{id}/escalate-to-sebi returns the full draft (including
text_document). By default it changes nothing; ?mark_escalated=true also
records the escalation. Before Phase 2a it always failed DraftSAROut
validation (text_document was never filled in).
"""
import uuid
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.models import Alert, Base, Instrument, InstrumentType
from app.db.session import get_db
from app.main import app

KEY = "sar-test-key"


def test_escalate_to_sebi_returns_draft_text(monkeypatch):
    monkeypatch.setenv("SENTINEL_API_KEY", KEY)
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    inst = Instrument(id=str(uuid.uuid4()), symbol="TESTCO", exchange="NSE",
                      instrument_type=InstrumentType.EQUITY)
    now = datetime(2026, 11, 20, 5, 0)
    alert = Alert(instrument_id=inst.id, pattern_type="volume_spike", severity="high", score=0.8,
                  accounts_involved=[], window_start=now, window_end=now + timedelta(hours=6),
                  event_date=now.date(), explanation="12x volume", status="open",
                  escalated_to_sebi=False, source="live_fyers")
    db.add_all([inst, alert])
    db.commit()

    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    url = f"/api/alerts/{alert.id}/escalate-to-sebi"
    try:
        draft = client.post(url, headers={"X-API-Key": KEY})          # default: draft only
        db.refresh(alert)
        status_after_draft = (alert.status, alert.escalated_to_sebi)
        from_open = client.post(url + "?mark_escalated=true&reason=Reviewed%20and%20submitted%20via%20SCORES",
                                headers={"X-API-Key": KEY})
        client.patch(f"/api/alerts/{alert.id}/status", headers={"X-API-Key": KEY},
                     json={"new_status": "investigating", "notes": "Pulling the order logs for review"})
        no_reason = client.post(url + "?mark_escalated=true", headers={"X-API-Key": KEY})
        marked = client.post(url + "?mark_escalated=true&reason=Reviewed%20and%20submitted%20via%20SCORES",
                             headers={"X-API-Key": KEY})
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert draft.status_code == 200, draft.text
    body = draft.json()
    assert body["is_draft"] is True
    assert "NOT A REGULATORY DETERMINATION" in body["text_document"]
    assert status_after_draft == ("open", False)                       # viewing changes nothing

    assert no_reason.status_code == 422 and "reason" in no_reason.json()["detail"]
    assert from_open.status_code == 422 and "Cannot move" in from_open.json()["detail"]
    assert marked.status_code == 200, marked.text
    db.refresh(alert)
    assert alert.status == "escalated" and alert.escalated_to_sebi is True
    from app.db.models import AlertStatusEvent
    last = db.query(AlertStatusEvent).filter_by(alert_id=alert.id, to_status="escalated").one()
    assert last.actor == "api" and f"[SAR draft {marked.json()['case_reference']}]" in last.reason
