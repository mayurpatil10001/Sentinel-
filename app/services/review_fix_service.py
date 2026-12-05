"""
One-off corrections after the screen review of 2026-12-05.

    python -m app.services.review_fix_service <database file>

Backs the database up first, and writes the deleted near-misses to a JSON file beside the backup. Every changed
alert gets a row in its status history and every entity change is in the entity event log, so nothing changes
silently. Running it twice changes nothing. Never writes or changes a verdict.
"""
from __future__ import annotations

import json
from pathlib import Path

from app.db.models import Alert, AlertStatusEvent, DetectorCandidate, Instrument, InstrumentType
from app.services.eod_alert_service import L3_PATTERN
from app.services.public_detection_service import OUT_OF_SCOPE, out_of_scope

ACTOR = "system"


def cap_l3_severity(db) -> int:
    """Alerts from the anomaly layer alone are at most medium."""
    rows = db.query(Alert).filter(Alert.pattern_type == L3_PATTERN, Alert.severity.notin_(("low", "medium"))).all()
    for a in rows:
        db.add(AlertStatusEvent(alert_id=a.id, kind="correction", actor=ACTOR,
                                reason=f"Severity {a.severity} → medium: alerts from the anomaly layer alone are capped at medium."))
        a.severity = "medium"
    db.commit()
    return len(rows)


def bad_near_misses(db) -> list:
    """End-of-day basis-distortion near-misses, and any near-miss on the wrong side of its threshold."""
    return [c for c in db.query(DetectorCandidate)
            if (c.pattern_type == "basis_distortion" and c.source == "eod") or c.value * c.threshold_value <= 0]


def delete_near_misses(db, keep_dir: Path) -> int:
    rows = bad_near_misses(db)
    if rows:
        keep_dir.mkdir(parents=True, exist_ok=True)
        cols = [c.name for c in DetectorCandidate.__table__.columns]
        (keep_dir / "near-misses-deleted-20261205.json").write_text(json.dumps(
            [{k: getattr(r, k) for k in cols} for r in rows], default=str, indent=1), encoding="utf-8")
        for r in rows:
            db.delete(r)
        db.commit()
    return len(rows)


def close_out_of_scope(db, platform) -> dict:
    """
    Instruments that are not company shares are labelled non_equity; their alerts that are not closed are closed as
    inconclusive by the system. The closing event is kind "scope", which is never turned into a verdict.
    """
    ms = platform.market_store
    days = ms.dates("cm_bhavcopy")
    skip = out_of_scope(ms, days[-1]) if days else set()
    labelled, closed = 0, []
    for inst in db.query(Instrument).filter(Instrument.symbol.in_(sorted(skip)), Instrument.exchange == "NSE"):
        if inst.instrument_type != InstrumentType.NON_EQUITY:
            inst.instrument_type, labelled = InstrumentType.NON_EQUITY, labelled + 1
        for a in db.query(Alert).filter(Alert.instrument_id == inst.id, Alert.status != "closed"):
            db.add(AlertStatusEvent(alert_id=a.id, kind="scope", from_status=a.status, to_status="closed",
                                    outcome="inconclusive", actor=ACTOR, reason=OUT_OF_SCOPE))
            a.status = "closed"
            closed.append(f"{inst.symbol} {a.pattern_type} {a.event_date}")
    db.commit()
    return {"labelled": labelled, "closed": len(closed), "alerts": closed}


def run(db, platform, keep_dir: Path) -> dict:
    from app.services import network_service
    return {"entities_separated": network_service.separate_legal_forms(db, ACTOR),
            "l3_capped": cap_l3_severity(db),
            "near_misses_deleted": delete_near_misses(db, keep_dir),
            "out_of_scope": close_out_of_scope(db, platform)}


def main(path: str) -> None:
    import os
    os.environ["DATABASE_URL"] = f"sqlite:///{Path(path).as_posix()}"
    from app.db.session import SessionLocal, init_db
    from app.platform.profile import get_platform
    import sqlite3
    from datetime import datetime
    backups = Path(path).parent / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    out = backups / f"{Path(path).stem}_{datetime.utcnow():%Y%m%dT%H%M%S}_before_review_fixes.db"
    src, dst = sqlite3.connect(path), sqlite3.connect(out)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    print("backup:", out.name)
    init_db()
    db = SessionLocal()
    try:
        for k, v in run(db, get_platform(), backups).items():
            print(k, v)
    finally:
        db.close()


if __name__ == "__main__":
    import sys
    main(sys.argv[1])
