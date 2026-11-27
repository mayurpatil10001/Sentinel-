"""
tests/test_r3b_no_pfutp_in_api.py
====================================
R3-B regression guard: live alert API payloads must NOT contain a
'pfutp_clause' field. PFUTP clause references belong only in the
SAR export (sebi_report.py), not in the alert list JSON response.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from datetime import datetime, date, timezone

from app.db.models import Base, Alert, Instrument, InstrumentType
from app.db.session import get_db
from app.main import app


@pytest.fixture(scope="module")
def _engine():
    e = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(e)
    return e


@pytest.fixture(scope="module")
def _session(_engine):
    Session = sessionmaker(bind=_engine)
    s = Session()
    # Insert a minimal instrument + alert
    inst = Instrument(
        id="TEST_R3B",
        symbol="TESTSTOCK",
        exchange="NSE",
        instrument_type=InstrumentType.EQUITY,
    )
    s.add(inst)
    s.commit()
    alert = Alert(
        id="alert-r3b-01",
        instrument_id="TEST_R3B",
        pattern_type="volume_spike",
        severity="medium",
        score=0.55,
        accounts_involved=[],
        window_start=datetime(2026, 11, 10, 3, 45),
        window_end=datetime(2026, 11, 10, 10, 0),
        event_date=date(2026, 11, 10),
        explanation="Test alert for R3-B regression guard.",
        status="open",
        source="live_fyers",
    )
    s.add(alert)
    s.commit()
    yield s
    s.close()


@pytest.fixture(scope="module")
def client(_engine, _session):
    def override_db():
        Session = sessionmaker(bind=_engine)
        db = Session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


class TestNoPfutpClauseInAlertApi:
    def test_alert_list_has_no_pfutp_clause_field(self, client):
        """
        The /api/alerts endpoint must NOT include 'pfutp_clause' in any
        alert object. PFUTP clause text belongs only in SAR exports.
        """
        r = client.get("/api/alerts")
        assert r.status_code == 200
        data = r.json()
        alerts = data.get("alerts", data) if isinstance(data, dict) else data
        if isinstance(alerts, list):
            for a in alerts:
                assert "pfutp_clause" not in a, (
                    f"Alert {a.get('id')} contains 'pfutp_clause' field in API response. "
                    "PFUTP clause text must only appear in SAR exports (sebi_report.py)."
                )

    def test_alert_detail_has_no_pfutp_clause_field(self, client):
        """
        The /api/alerts/{id} endpoint must NOT include 'pfutp_clause'.
        """
        r = client.get("/api/alerts/alert-r3b-01")
        assert r.status_code == 200
        data = r.json()
        assert "pfutp_clause" not in data, (
            "Alert detail endpoint contains 'pfutp_clause' field. "
            "PFUTP clause text must only appear in SAR exports."
        )
