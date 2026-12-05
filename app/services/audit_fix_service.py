"""
One-off corrections of alerts written before the fixes of 2026-12-04 (docs/ALERT_AUDIT_2026-12-04.md).

    python -m app.services.audit_fix_service <database file>

Backs the database up first. Every changed alert gets a "correction" row in its status history, so nothing changes
silently. Running it twice changes nothing. Never touches verdicts.
"""
from __future__ import annotations

import re
from collections import Counter
from datetime import date

from sqlalchemy import text

from app.alerts.manager import _escalation_tier
from app.db.models import Alert, AlertStatusEvent, Instrument, InstrumentType
from app.services.eod_alert_service import l3_severity

ACTOR = "audit fix 2026-12-04"
EOD = "eod_daily"
CHILD_TABLES = ("alerts", "orders", "trades", "detector_candidates")
_DAY = re.compile(r"\d{4}-\d\d-\d\d")


def _note(db, alert: Alert, reason: str) -> None:
    db.add(AlertStatusEvent(alert_id=alert.id, kind="correction", reason=reason, actor=ACTOR))


def event_dates(db) -> list[dict]:
    """Alerts whose event date is not the last day of their run: [{id, symbol, key, old_date, new_date}]."""
    out = []
    for a in db.query(Alert).filter(Alert.pattern_type.in_(("sustained_volume", "circuit_streak"))):
        m = re.search(r"Sessions: \[(.*?)\]|trading days \((.*?)\)", a.explanation)
        days = _DAY.findall(m.group(0)) if m else []
        if days and days[-1] != a.event_date.isoformat():
            out.append({"id": a.id, "symbol": a.instrument.symbol, "key": a.pattern_type,
                        "old_date": a.event_date.isoformat(), "new_date": days[-1]})
    return out


def fix_alerts(db, platform) -> Counter:
    """Severity cap, "[TIER n]" label, client counts and the numbers missing from explanations."""
    n = Counter()
    for a in db.query(Alert).filter(Alert.source == EOD).all():
        new = l3_severity(a.pattern_type, a.score)
        if new != a.severity:
            _note(db, a, f"Severity {a.severity} → {new}: public end-of-day data is capped at high.")
            a.severity = new
            n["severity"] += 1
        if "basis_distortion rule fired" in a.explanation:
            a.explanation = a.explanation.replace("basis_distortion rule fired", _basis_text(platform, a) + ".")
            n["basis_numbers"] += 1
        if a.pattern_type == "bulk_deal_roundtrip" and a.clients_count is None:
            clients = _clients(platform, a)
            if clients:
                a.clients_count, a.occurrences = len(clients), 1
                a.explanation += " All clients that bought and sold: " + "; ".join(
                    f"{c} ({share:.1%} of the day's volume)" for c, share in clients) + "."
                n["clients"] += 1
    for a in db.query(Alert).filter(Alert.detected_at >= date(2026, 11, 30)).all():
        body = re.sub(r"^\[TIER \d\] ", "", a.explanation)
        labelled = f"[TIER {_escalation_tier(a.score, a.severity)}] {body}"
        if labelled != a.explanation:
            a.explanation = labelled
            n["tier_label"] += 1
    db.commit()
    return n


def _basis_text(platform, a: Alert) -> str:
    f = platform.market_store.read("fo_bhavcopy", a.event_date, a.event_date)
    f = f[(f["instrument"] == "STF") & (f["symbol"] == a.instrument.symbol)].sort_values("expiry")
    if f.empty:
        return "basis check on end-of-day prices (no futures price stored)"
    r = f.iloc[0]
    return (f"{a.instrument.symbol}: futures {r['close']:,.2f} (expiry {str(r['expiry'])[:10]}) against a cash close of "
            f"{r['underlying']:,.2f}, a gap of {r['close'] / r['underlying'] - 1:+.2%}. The two prices have different "
            "timestamps (closing auction and 15:40), so this is not a valid basis")


def _clients(platform, a: Alert) -> list[tuple]:
    from app.detection.bulk_deal_roundtrip import detect_bulk_deal_roundtrips
    ms, day, deals = platform.market_store, a.event_date, []
    start = date.fromordinal(day.toordinal() - 5)
    for ds in ("bulk_deals", "block_deals"):
        df = ms.read(ds, start, day)
        deals += [{**r, "day": r["date"]} for r in df.to_dict("records") if r["symbol"] == a.instrument.symbol]
    cm = ms.read("cm_bhavcopy", day, day, columns=["symbol", "volume"])
    vol = float(cm[cm["symbol"] == a.instrument.symbol]["volume"].sum())
    sig = detect_bulk_deal_roundtrips(deals, day, context={a.instrument.symbol: {"volume": vol}}) if vol else []
    return [(c["client"], c["share_of_volume"]) for c in sig[0].evidence["clients"]] if sig else []


def fix_instruments(db, real_symbols: set) -> dict:
    """Real instruments tagged synthetic_demo become live_fyers; two rows for one symbol become one (the index row)."""
    merged = 0
    by_key: dict = {}
    for i in db.query(Instrument).order_by(Instrument.created_at, Instrument.id).all():
        by_key.setdefault((i.symbol, i.exchange), []).append(i)
    for rows in by_key.values():
        rows.sort(key=lambda i: i.instrument_type == InstrumentType.FUTURE)       # the future without an expiry goes
        for extra in rows[1:]:
            for t in CHILD_TABLES:
                db.execute(text(f"UPDATE {t} SET instrument_id = :k WHERE instrument_id = :d"), {"k": rows[0].id, "d": extra.id})
            db.delete(extra)
            merged += 1
    db.flush()
    demo = db.query(Instrument).filter(Instrument.source == "synthetic_demo").all()
    real = [i for i in demo if i.symbol in real_symbols]
    for i in real:
        i.source = "live_fyers"
    db.commit()
    return {"retagged": len(real), "merged": merged, "left_as_demo": sorted(i.symbol for i in demo if i not in real)}


def real_symbols(platform) -> set:
    """Every symbol in the stored CM files (renamed companies included), F&O underlyings and the scanned indices."""
    from app.detection.fyers_adapters import OPTION_CHAIN_UNDERLYINGS
    ms, out = platform.market_store, set(OPTION_CHAIN_UNDERLYINGS)
    days = ms.dates("cm_bhavcopy")
    for d in days[::20] + days[-1:]:
        out |= set(ms.read("cm_bhavcopy", d, d, columns=["symbol"])["symbol"])
    fo = ms.dates("fo_bhavcopy")
    if fo:
        out |= set(ms.read("fo_bhavcopy", fo[-1], fo[-1], columns=["symbol"])["symbol"])
    return out


def run(db, platform) -> dict:
    from app.services import date_fix_service
    dates = event_dates(db)
    fixed = date_fix_service.apply(db, {"alerts": dates, "near_misses": []})
    db.expire_all()
    for d in dates:
        a = db.get(Alert, d["id"])
        if a is not None:
            _note(db, a, f"Event date {d['old_date']} → {d['new_date']}: the last day of the run.")
    db.commit()
    return {"event_dates": dates, "date_fix": fixed, "alerts": dict(fix_alerts(db, platform)),
            "instruments": fix_instruments(db, real_symbols(platform))}


def main(path: str) -> None:
    import os
    from pathlib import Path
    os.environ["DATABASE_URL"] = f"sqlite:///{Path(path).as_posix()}"
    from app.db.session import SessionLocal, init_db
    from app.platform.profile import get_platform
    from app.services import date_fix_service
    print("backup:", date_fix_service.backup(path, str(Path(path).parent / "backups")).name)
    init_db()
    db = SessionLocal()
    try:
        for k, v in run(db, get_platform()).items():
            print(k, v)
    finally:
        db.close()


if __name__ == "__main__":
    import sys
    main(sys.argv[1])
