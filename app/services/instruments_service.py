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


# ── investigation page data (desktop Alerts / Review Queue) ──────────────────
def price_window(symbol: str, event_date, before: int = 50, after: int = 10) -> list:
    """Up to 60 stored trading days of close / volume around `event_date` from the public CM files, oldest
    first. [] when the market store has none (the chart then shows its empty state)."""
    from datetime import date as _date
    from app.platform.profile import get_platform
    ms = get_platform().market_store
    day = _date.fromisoformat(str(event_date)[:10]) if event_date else None
    days = ms.dates("cm_bhavcopy")
    if not days or day is None:
        return []
    i = next((k for k, d in enumerate(days) if d >= day), len(days))
    pick = days[max(0, i - before): i + after]
    if not pick:
        return []
    df = ms.read("cm_bhavcopy", pick[0], pick[-1], columns=["symbol", "close", "volume"])
    df = df[df["symbol"] == symbol].groupby("date", as_index=False).agg({"close": "last", "volume": "sum"})
    return [{"date": str(r["date"])[:10], "close": float(r["close"]), "volume": float(r["volume"])}
            for r in df.sort_values("date").to_dict("records")]


PEER_FEATURES = (("log_volume", "Volume"), ("log_return", "Return"), ("delivery_pct", "Delivery %"))


def peer_comparison(symbol: str, event_date) -> list:
    """This stock's z vs its own baseline on the event day (latest stored day ≤ it) next to its peer group's
    median z for volume, return and delivery. [] when no residuals are stored."""
    from datetime import date as _date
    from app.platform.profile import get_platform
    ms = get_platform().market_store
    day = _date.fromisoformat(str(event_date)[:10]) if event_date else None
    days = [d for d in ms.dates("residuals") if day is None or d <= day]
    if not days:
        return []
    cols = ["symbol", "peer_group"] + [f"{f}_z" for f, _ in PEER_FEATURES] + [f"{f}_pz" for f, _ in PEER_FEATURES]
    df = ms.read("residuals", days[-1], days[-1], columns=cols)
    row = df[df["symbol"] == symbol]
    if row.empty:
        return []
    r = row.iloc[0]
    peers = df[(df["peer_group"] == r["peer_group"]) & (df["symbol"] != symbol)]
    out = []
    for f, label in PEER_FEATURES:
        v, med = r.get(f"{f}_z"), peers[f"{f}_z"].median() if len(peers) else None
        out.append({"feature": label, "stock_z": None if v != v else float(v),
                    "peer_median_z": None if med is None or med != med else float(med),
                    "vs_peers_z": None if r.get(f"{f}_pz") != r.get(f"{f}_pz") else float(r.get(f"{f}_pz")),
                    "day": days[-1].isoformat(), "peers": int(len(peers))})
    return out
