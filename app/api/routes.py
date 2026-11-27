"""
Legacy endpoints (no prefix, backward compatible). Thin wrappers over
app/services/alerts_service.py.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.schemas import AlertOut, DetectionRunRequest, EvidenceLogOut
from app.security.api_auth import require_api_key
from app.services import alerts_service

router = APIRouter()


@router.get("/health")
def health():
    return {"status": "ok"}


@router.post("/detect/spoofing", response_model=list[AlertOut], dependencies=[Depends(require_api_key)])
def run_detection(req: DetectionRunRequest, db: Session = Depends(get_db)):
    """
    Runs the spoofing/layering detector over all stored orders for the
    given instrument and persists any resulting alerts via the alert manager
    (deduplication + escalation tier applied automatically).
    """
    return alerts_service.run_spoofing(db, req.instrument_id, req.window_minutes)


@router.get("/alerts", response_model=list[AlertOut])
def list_alerts(db: Session = Depends(get_db)):
    return alerts_service.list_all_alerts(db)


@router.get("/alerts/{alert_id}/evidence-log", response_model=EvidenceLogOut, dependencies=[Depends(require_api_key)])
def get_evidence_log(alert_id: str, db: Session = Depends(get_db)):
    """
    Returns the raw, exact order-level log slice behind an alert:
    timestamp, quantity, price, exchange, session, account — for
    independent verification by SEBI/exchanges.
    """
    return alerts_service.get_evidence_log(db, alert_id)
