"""
app/api/instruments.py
======================
GET /api/instruments       — list all instruments with last-alert status
GET /api/instruments/{id}  — single instrument detail
Thin wrappers over app/services/instruments_service.py.
"""
from typing import Optional

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.schemas import InstrumentDetailOut, InstrumentOut
from app.services import instruments_service

router = APIRouter(prefix="/api/instruments", tags=["instruments"])


@router.get("", response_model=list[InstrumentOut])
def list_instruments(
    exchange: Optional[str] = None,
    instrument_type: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """
    List all instruments. Optional filters: exchange, instrument_type.
    Each instrument includes computed last_alert_severity from the
    most recent open alert in the last 24 hours (or None if clean).
    """
    return instruments_service.list_instruments(db, exchange=exchange, instrument_type=instrument_type)


@router.get("/{instrument_id}", response_model=InstrumentDetailOut)
def get_instrument(instrument_id: str, db: Session = Depends(get_db)):
    """Full detail for one instrument by ID."""
    return instruments_service.get_instrument(db, instrument_id)
