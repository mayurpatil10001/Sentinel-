"""
Migration for event dates set by the old epoch → session-date conversion (2026-11-30).

The old `datetime.utcfromtimestamp(ts).astimezone(IST)` returned the UTC date on an IST machine, so a candle
whose epoch falls between 18:30 and 24:00 UTC (00:00–05:30 IST of the next day, e.g. a midnight-IST stamp)
was dated one day early. Alerts don't store the candle epoch, so affected rows are found against the real
candles: for each symbol with live_fyers alerts from the daily-candle path, the candles over the alerts' date
range give {old date → IST date}; an alert (or a live near-miss of those detectors) is affected only if its
event_date is an old date that differs from its candle's IST date.

apply(): backs up the database first (SQLite online backup); then per affected alert shifts event_date and its
window by the day difference; when another alert already holds (instrument, pattern, new date) the two are
merged with the existing rule (highest score kept, occurrences summed, latest last_seen_at, escalated if any,
merged IDs in the migration audit log) and the merged-away alert's status events, verdicts and evidence-access
rows are re-keyed to the keeper (verdict CONTENT is unchanged; the keeper keeps its own feature snapshot, or
takes the merged one if it has none). Cases are rebuilt. Near-misses are shifted the same way (a collision keeps
the existing reviewed / first row). Every fixed alert is recorded in `alert_date_fixes`, so a second run does
nothing (idempotent).
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from sqlalchemy import bindparam, text

logger = logging.getLogger(__name__)
DAILY_PATTERNS = ("volume_spike", "price_anomaly", "thin_volume_pump", "momentum_reversal", "sustained_volume")
DAILY_THRESHOLDS = ("volume_spike_medium_x", "zscore_medium", "thin_vol_price_pct", "pump_runup_3d_pct",
                    "sustained_vol_ratio")
_DDL = ("CREATE TABLE IF NOT EXISTS alert_date_fixes (alert_id VARCHAR(36) PRIMARY KEY, old_date DATE NOT NULL, "
        "new_date DATE NOT NULL, merged_into VARCHAR(36), fixed_at DATETIME NOT NULL)")


def date_map(candles: list) -> dict:
    """[epoch, ...] candles → {old (wrong) date: IST date} where they differ."""
    from app.workers.detection_worker import ist_session_date, legacy_session_date
    out = {}
    for c in candles:
        ts = c[0] if isinstance(c, (list, tuple)) else c["timestamp"]
        old, new = legacy_session_date(ts), ist_session_date(ts)
        if old != new:
            out[old] = new
    return out


def find_affected(db, candles_for: Callable[[str, object, object], list]) -> dict:
    """candles_for(symbol, start_date, end_date) → daily candles. Returns {"alerts": [...], "near_misses": [...]}."""
    exists = db.execute(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alert_date_fixes'")).fetchone()
    done = {r[0] for r in db.execute(text("SELECT alert_id FROM alert_date_fixes"))} if exists else set()
    rows = db.execute(text(
        "SELECT a.id, i.symbol, a.pattern_type, a.event_date FROM alerts a JOIN instruments i ON i.id = a.instrument_id "
        "WHERE a.source = 'live_fyers' AND a.pattern_type IN :p").bindparams(
        bindparam("p", expanding=True)), {"p": list(DAILY_PATTERNS)}).fetchall()
    nms = db.execute(text(
        "SELECT id, symbol, threshold_name, event_date FROM detector_candidates WHERE source = 'live_fyers' "
        "AND threshold_name IN :t").bindparams(bindparam("t", expanding=True)),
        {"t": list(DAILY_THRESHOLDS)}).fetchall()
    by_sym: dict = {}
    for r in rows:
        if r[0] not in done:
            by_sym.setdefault(r[1], []).append(("alert", r))
    for r in nms:
        by_sym.setdefault(r[1], []).append(("near_miss", r))
    out = {"alerts": [], "near_misses": [], "symbols_checked": 0}
    for sym, items in by_sym.items():
        dates = [_d(r[3]) for _, r in items]
        m = date_map(candles_for(sym, min(dates) - timedelta(days=5), max(dates) + timedelta(days=5)))
        out["symbols_checked"] += 1
        for kind, r in items:
            d = _d(r[3])
            if d in m:
                rec = {"id": r[0], "symbol": sym, "key": r[2], "old_date": d.isoformat(), "new_date": m[d].isoformat()}
                out["alerts" if kind == "alert" else "near_misses"].append(rec)
    return out


def _d(v):
    return v if hasattr(v, "isoformat") and not isinstance(v, str) else datetime.fromisoformat(str(v)[:10]).date()


def backup(db_path: str, dest_dir: str) -> Path:
    dest = Path(dest_dir)
    dest.mkdir(parents=True, exist_ok=True)
    out = dest / f"{Path(db_path).stem}_{datetime.utcnow():%Y%m%dT%H%M%S}_before_event_date_fix.db"
    src, dst = sqlite3.connect(db_path), sqlite3.connect(out)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return out


def apply(db, affected: dict) -> dict:
    """Shift / merge the affected rows (call backup() first). Idempotent via alert_date_fixes."""
    from app.db.session import _audit_merge
    db.execute(text(_DDL))
    moved = merged = nm_moved = nm_dropped = 0
    keepers = set()
    for a in affected["alerts"]:
        if db.execute(text("SELECT 1 FROM alert_date_fixes WHERE alert_id = :i"), {"i": a["id"]}).fetchone():
            continue
        row = db.execute(text("SELECT id, instrument_id, pattern_type, score, occurrences, last_seen_at, detected_at, "
                              "status, escalated_to_sebi, window_start, window_end FROM alerts WHERE id = :i"),
                         {"i": a["id"]}).mappings().fetchone()
        if row is None:
            continue
        shift = (_d(a["new_date"]) - _d(a["old_date"])).days
        other = db.execute(text("SELECT id, score, occurrences, last_seen_at, detected_at, status, escalated_to_sebi "
                                "FROM alerts WHERE instrument_id = :n AND pattern_type = :p AND event_date = :d "
                                "AND id != :i"), {"n": row["instrument_id"], "p": row["pattern_type"],
                                                  "d": a["new_date"], "i": a["id"]}).mappings().fetchone()
        if other is None:
            db.execute(text("UPDATE alerts SET event_date = :d, window_start = :ws, window_end = :we WHERE id = :i"),
                       {"d": a["new_date"], "ws": _shift(row["window_start"], shift),
                        "we": _shift(row["window_end"], shift), "i": a["id"]})
            keeper_id, into = a["id"], None
            moved += 1
        else:
            pair = sorted([dict(row), dict(other)], key=lambda r: (-(r["score"] or 0.0), str(r["detected_at"] or "9"), r["id"]))
            keeper, loser = pair
            _audit_merge(keeper["id"], [loser], a["new_date"])
            _rekey(db, loser["id"], keeper["id"])
            seen = [r["last_seen_at"] for r in pair if r["last_seen_at"] is not None]
            db.execute(text("DELETE FROM alerts WHERE id = :i"), {"i": loser["id"]})
            db.execute(text("UPDATE alerts SET event_date = :d, occurrences = :o, last_seen_at = :s, "
                            "escalated_to_sebi = :e WHERE id = :i"),
                       {"d": a["new_date"], "o": sum((r["occurrences"] or 1) for r in pair),
                        "s": max(seen) if seen else None, "e": any(bool(r["escalated_to_sebi"]) for r in pair),
                        "i": keeper["id"]})
            if keeper["id"] == a["id"]:     # the moved row won: give it the new window too
                db.execute(text("UPDATE alerts SET window_start = :ws, window_end = :we WHERE id = :i"),
                           {"ws": _shift(row["window_start"], shift), "we": _shift(row["window_end"], shift),
                            "i": keeper["id"]})
            keeper_id, into = keeper["id"], keeper["id"]
            merged += 1
        keepers.add(keeper_id)
        db.execute(text("INSERT INTO alert_date_fixes VALUES (:i, :o, :n, :m, :t)"),
                   {"i": a["id"], "o": a["old_date"], "n": a["new_date"], "m": into, "t": datetime.utcnow()})
    for nm in affected["near_misses"]:
        clash = db.execute(text("SELECT id FROM detector_candidates WHERE symbol = :s AND threshold_name = :t "
                                "AND event_date = :d AND id != :i"),
                           {"s": nm["symbol"], "t": nm["key"], "d": nm["new_date"], "i": nm["id"]}).fetchone()
        if clash:          # the row already at the correct date stays; this wrongly dated duplicate goes
            db.execute(text("DELETE FROM detector_candidates WHERE id = :i AND review_label IS NULL"), {"i": nm["id"]})
            nm_dropped += 1
        else:
            db.execute(text("UPDATE detector_candidates SET event_date = :d WHERE id = :i"),
                       {"d": nm["new_date"], "i": nm["id"]})
            nm_moved += 1
    db.commit()
    if keepers:
        from app.services import ai_service, verdict_service
        for k in keepers:
            verdict_service.rebuild_case(db, k)
        ai_service.reset_cache()
    return {"alerts_moved": moved, "alerts_merged": merged, "near_misses_moved": nm_moved,
            "near_misses_dropped": nm_dropped}


def _shift(v, days: int):
    if v is None or not days:
        return v
    dt = v if isinstance(v, datetime) else datetime.fromisoformat(str(v))
    return dt + timedelta(days=days)


def _rekey(db, loser: str, keeper: str) -> None:
    """Child rows of a merged-away alert move to the keeper (verdict content unchanged; audit-logged by the caller)."""
    for t in ("alert_status_events", "verdicts", "evidence_access_log", "alert_market_data"):
        if db.execute(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:t"), {"t": t}).fetchone():
            db.execute(text(f"UPDATE {t} SET alert_id = :k WHERE alert_id = :l"), {"k": keeper, "l": loser})
    has = db.execute(text("SELECT 1 FROM alert_features WHERE alert_id = :k"), {"k": keeper}).fetchone()
    if has:
        db.execute(text("DELETE FROM alert_features WHERE alert_id = :l"), {"l": loser})
    else:
        db.execute(text("UPDATE alert_features SET alert_id = :k WHERE alert_id = :l"), {"k": keeper, "l": loser})
    db.execute(text("DELETE FROM cases WHERE alert_id = :l"), {"l": loser})


def fyers_candles(adapter) -> Callable:
    """candles_for() backed by the live Fyers history API (daily candles)."""
    def get(symbol, start, end):
        from app.workers.detection_worker import build_fyers_symbol
        import time
        last = None
        for itype in ("EQUITY", "INDEX"):          # indices use the -INDEX symbol form
            time.sleep(0.4)                        # Fyers Standard plan: 5 requests / second
            try:
                return adapter.get_history(build_fyers_symbol(symbol, itype) or symbol, resolution="D",
                                           from_date=start.isoformat(), to_date=end.isoformat())
            except Exception as e:
                last = e
        raise last
    return get
