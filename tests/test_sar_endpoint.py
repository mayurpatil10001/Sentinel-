"""
tests/test_sar_endpoint.py
==========================
POST /api/alerts/{id}/escalate-to-sebi returns the full draft (including
text_document) and marks the alert escalated. Before Phase 2a it always
failed DraftSAROut validation (text_document was never filled in).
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
    try:
        resp = TestClient(app).post(f"/api/alerts/{alert.id}/escalate-to-sebi", headers={"X-API-Key": KEY})
    finally:
        app.dependency_overrides.pop(get_db, None)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_draft"] is True
    assert "DRAFT" in body["text_document"]
    db.refresh(alert)
    assert alert.status == "escalated" and alert.escalated_to_sebi is True
