"""
Instrument service: list and detail with last-alert status.
Moved out of app/api/instruments.py. Returns schemas, never ORM rows.
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from app.db.models import Alert, Instrument
from app.schemas.schemas import InstrumentDetailOut, InstrumentOut
from app.services.errors import NotFound

_SEV_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}


def _last_alert_info(db: Session, instrument_id: str) -> dict:
    """Return the highest-severity open alert for this instrument in the last 24 h."""
    cutoff = datetime.utcnow() - timedelta(hours=24)
    alerts = (
        db.query(Alert)
        .filter(
            Alert.instrument_id == instrument_id,
            Alert.status.in_(["open", "investigating"]),
            Alert.detected_at >= cutoff,
        )
        .all()
    )
    if not alerts:
        return {"last_alert_severity": None, "last_alert_pattern": None, "open_alert_count": 0}

    top = max(alerts, key=lambda a: _SEV_RANK.get(a.severity, 0))
    return {
        "last_alert_severity": top.severity,
        "last_alert_pattern": top.pattern_type,
        "open_alert_count": len(alerts),
    }


def _instrument_to_out(inst: Instrument, db: Session, cls=InstrumentOut):
    info = _last_alert_info(db, inst.id)
    return cls(
        id=inst.id,
        symbol=inst.symbol,
        exchange=inst.exchange,
        instrument_type=inst.instrument_type.value if hasattr(inst.instrument_type, "value") else str(inst.instrument_type),
        underlying_symbol=inst.underlying_symbol,
        strike_price=inst.strike_price,
        expiry_date=inst.expiry_date.isoformat() if inst.expiry_date else None,
        option_type=inst.option_type,
        avg_daily_volume_30d=inst.avg_daily_volume_30d,
        avg_order_size_30d=inst.avg_order_size_30d,
        avg_daily_turnover_30d=inst.avg_daily_turnover_30d,
        **info,
    )


def list_instruments(
    db: Session, exchange: Optional[str] = None, instrument_type: Optional[str] = None,
) -> list[InstrumentOut]:
    """All instruments (optionally filtered), each with its last 24 h open-alert status."""
    q = db.query(Instrument)
    if exchange:
        q = q.filter(Instrument.exchange == exchange.upper())
    if instrument_type:
        q = q.filter(Instrument.instrument_type == instrument_type)
    return [_instrument_to_out(i, db) for i in q.order_by(Instrument.symbol).all()]


def get_instrument(db: Session, instrument_id: str) -> InstrumentDetailOut:
    inst = db.query(Instrument).filter(Instrument.id == instrument_id).first()
    if not inst:
        raise NotFound("Instrument not found")
    return _instrument_to_out(inst, db, InstrumentDetailOut)
