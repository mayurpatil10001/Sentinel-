"""
Feature snapshot at alert creation (build-prompt Phase 3, principle 2: features frozen at detection time).

The first snapshot of an alert is kept; later dedup updates append theirs to `history`. L1 residuals and
L3 scores are taken from the latest stored day STRICTLY BEFORE the alert's event date (what was known when
the alert fired — no look-ahead); missing data is NaN.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone

from app.db.models import AlertFeatures
from app.nirikshak_ai.normality.cusum import NAMES as CUSUM_NAMES
from app.nirikshak_ai.normality.features import FEATURES as L1_FEATURES
from app.nirikshak_ai import feature_library
from app.nirikshak_ai.schema import FEATURE_NAMES, SCHEMA_VERSION, build_vector, liquidity_bucket

logger = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))
INTELLIGENCE = (("network_proximity", "proximity", "lib_network_proximity"), ("fingerprint_matches", "similarity", "lib_fingerprint_match"),
                ("forecast", "rank_30d", "lib_forecast_risk_30d"))


def _latest_row(ms, dataset: str, symbol: str, before, columns: list):
    days = [d for d in ms.dates(dataset) if before is None or d < before]
    if not days:
        return {}, None
    df = ms.read(dataset, days[-1], days[-1], columns=["symbol"] + columns)
    row = df[df["symbol"] == symbol]
    return (row.iloc[0].to_dict() if len(row) else {}), days[-1]


def _history(ms, symbol: str, before, columns: list, n: int = feature_library.WINDOW + 1) -> list:
    """The symbol's residual rows for the last n stored days strictly before `before` (oldest first)."""
    days = [d for d in ms.dates("residuals") if before is None or d < before][-n:]
    if not days:
        return []
    df = ms.read("residuals", days[0], days[-1], columns=["symbol", "date"] + columns)
    df = df[df["symbol"] == symbol].sort_values("date")
    return df.to_dict("records")


def _clean(v):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else v


def build_snapshot(alert, instrument, platform=None) -> dict:
    when = alert.detected_at or datetime.utcnow()
    ist = when.replace(tzinfo=timezone.utc).astimezone(IST)
    minute = (ist.hour * 60 + ist.minute) - (9 * 60 + 15)
    dte = None
    if getattr(instrument, "expiry_date", None) is not None:
        dte = (instrument.expiry_date.date() - ist.date()).days
    context = {
        "instrument_type": getattr(getattr(instrument, "instrument_type", None), "value",
                                   str(getattr(instrument, "instrument_type", ""))),
        "liquidity_bucket": liquidity_bucket(getattr(instrument, "avg_daily_volume_30d", None)),
        "days_to_expiry": dte, "minute_of_session": minute if 0 <= minute <= 375 else None,
        "weekday": ist.weekday() if ist.weekday() < 5 else None, "source": alert.source,
    }
    l1, l3, lib = {}, {}, {}
    try:
        if platform is None:
            from app.platform.profile import get_platform
            platform = get_platform()
        ms = platform.market_store
        l1, l1_day = _latest_row(ms, "residuals", instrument.symbol, alert.event_date,
                                 [f"{f}_pz" for f in L1_FEATURES] + list(CUSUM_NAMES))
        lib = feature_library.compute(_history(ms, instrument.symbol, alert.event_date,
                                               [f"{f}_pz" for f in L1_FEATURES]))
        for dataset, column, feature in INTELLIGENCE:
            v = _clean(_latest_row(ms, dataset, instrument.symbol, alert.event_date, [column])[0].get(column))
            if v is not None:
                lib[feature] = float(v)
        l3, l3_day = _latest_row(ms, "anomaly", instrument.symbol, alert.event_date,
                                 ["anomaly_score", "anomaly_z", "score_source", "driver"])
        context.update({"l1_day": l1_day.isoformat() if l1_day else None,
                        "l3_day": l3_day.isoformat() if l3_day else None,
                        "l3_winner": _clean(l3.get("score_source")), "l3_driver": _clean(l3.get("driver"))})
    except Exception as e:   # no market store / profile: the snapshot just lacks L1/L3 (NaN)
        logger.info("Snapshot without L1/L3 for %s: %s", alert.id, e)
    l1 = {k: v for k, v in l1.items() if k != "symbol" and _clean(v) is not None}
    l3 = {k: v for k, v in l3.items() if k in ("anomaly_score", "anomaly_z") and _clean(v) is not None}
    vec = build_vector(alert.pattern_type, alert.score, alert.severity, context, l1, l3, lib)
    return {"schema_version": SCHEMA_VERSION, "features": [None if math.isnan(x) else x for x in vec],
            "feature_names": list(FEATURE_NAMES), "context": context}


def snapshot_alert(db, alert, instrument, platform=None) -> AlertFeatures:
    snap = build_snapshot(alert, instrument, platform)
    row = db.query(AlertFeatures).filter_by(alert_id=alert.id).first()
    if row is None:
        row = AlertFeatures(alert_id=alert.id, history=[], **snap)
        db.add(row)
    else:                                    # dedup update: keep the first snapshot, log the newer one
        row.history = list(row.history or []) + [{**snap, "at": datetime.utcnow().isoformat()}]
    db.commit()
    return row
