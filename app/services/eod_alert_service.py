"""
End-of-day daily cases → alerts (owner decision, 2026-11-29).

Only the cases on the Daily Case List — the top K by case_priority, K = the analyst budget (20) — become
alerts, with source `eod_daily`, through the normal create_or_update_alert() (dedup per instrument, pattern
and date; tier rules apply, so a score below tier 1 stays a signal). Lower-ranked signals stay signals only.
One alert per rule detector on the case (pattern = the detector, score = its rule score); a case with no rule
detector (L3 anomaly only) becomes one `l3_anomaly` alert scored by its anomaly score. Every explanation
carries the case's layer breakdown and the L3 winning channel. Verdicts on these alerts count for the
end-of-day detectors' threshold precision, so those thresholds can adapt in both directions.

An EOD-only scrip with no instrument row gets one (source eod_daily) with its median daily volume, so the
alert's threshold segment matches its near-misses' segment. The live scan uses a fixed watchlist; new
instrument rows don't change what it scans.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta

import pandas as pd

from app.alerts.manager import create_or_update_alert
from app.db.models import Instrument, InstrumentType
from app.detection.public_common import severity

logger = logging.getLogger(__name__)
SOURCE = "eod_daily"
L3_PATTERN = "l3_anomaly"


def _median_volumes(platform, day: date, symbols: list) -> dict:
    from app.detection import threshold_registry as reg
    from app.services.public_detection_service import _history
    hist = _history(platform.market_store, day, reg.get("circuit_streak_window") + 1)
    if hist.empty or "log_volume" not in hist:
        return {}
    med = hist[hist["symbol"].isin(symbols)].groupby("symbol")["log_volume"].median()
    return {s: math.exp(v) for s, v in med.items() if pd.notna(v)}


def _instrument(db, symbol: str, volume) -> Instrument:
    inst = db.query(Instrument).filter(Instrument.symbol == symbol, Instrument.exchange == "NSE").first()
    if inst is None:
        inst = Instrument(symbol=symbol, exchange="NSE", instrument_type=InstrumentType.EQUITY, source=SOURCE,
                          avg_daily_volume_30d=volume)
        db.add(inst)
        db.commit()
    elif inst.avg_daily_volume_30d is None and volume is not None:
        inst.avg_daily_volume_30d = volume        # fills a gap only; never overwrites a known value
        db.commit()
    return inst


def l3_severity(pattern: str, score: float) -> str:
    """Severity of an EOD alert: one from the anomaly layer alone is at most medium (an outlier, no rule fired)."""
    sev = severity(score)
    return "medium" if pattern == L3_PATTERN and sev not in ("low", "medium") else sev


def _context(case: dict, rank: int, k: int) -> str:
    from app.services.ai_service import breakdown_text
    win = case.get("score_source") or "—"
    drv = case.get("driver") or "—"
    z = case.get("anomaly_z")
    fused = case.get("fused_score")
    return (f"Daily Case List rank {rank} of {k}: case priority {case['case_priority']:.3f} (share of the day's cases ranked "
            f"below it){'' if fused is None else f'; fused score {fused:.3f}'}, from "
            f"{breakdown_text(case.get('priority_breakdown') or {})}. L3 winning channel: {win} (driver {drv}); "
            f"anomaly z {'—' if z is None else f'{z:.2f}'}.")


def promote_cases(db, platform, day: date, cases: list) -> dict:
    """cases: the briefing's case list (already the top K, in rank order)."""
    k = len(cases)
    vols = _median_volumes(platform, day, [c["symbol"] for c in cases])
    out = {"created": 0, "updated": 0, "deduplicated": 0, "suppressed": 0, "out_of_scope": 0, "cases": k}
    from app.services import live_guard
    from app.services.public_detection_service import out_of_scope
    skip = out_of_scope(platform.market_store, day)
    for rank, case in enumerate(cases, start=1):
        if not live_guard.allowed(case["symbol"]):
            out["suppressed"] += 1
            continue
        if case["symbol"] in skip:                      # ETFs and other non-equity: no alerts (anomaly cases included)
            out["out_of_scope"] += 1
            continue
        inst = _instrument(db, case["symbol"], vols.get(case["symbol"]))
        ctx = _context(case, rank, k)
        names = case.get("detectors") or []
        days = case.get("detector_days") or [None] * len(names)
        clients = case.get("clients_counts") or [None] * len(names)
        dets = list(zip(names, case.get("detector_scores") or [], case.get("explanations") or [], days, clients))
        if dets:
            items = [(d, sc, f"[EOD DAILY | {d} | UNVALIDATED_HEURISTIC] {ex} {ctx}", ev, n)
                     for d, sc, ex, ev, n in dets]
        else:
            a = case.get("anomaly_score")
            items = [(L3_PATTERN, float(a or 0.0),
                      f"[EOD DAILY | L3 ANOMALY] {case['symbol']} on {day}: unusual versus its own history and "
                      f"peers (most unusual: {', '.join(case.get('top_features') or []) or '—'}); no rule detector "
                      f"fired. {ctx} A statistical outlier, NOT a finding of manipulation.", None, None)]
        for pattern, score, expl, ev, n_clients in items:
            ev = date.fromisoformat(ev) if ev else day
            start = datetime(ev.year, ev.month, ev.day, 3, 45)          # 09:15 IST in UTC
            a, action = create_or_update_alert(db, inst, pattern, float(score), l3_severity(pattern, float(score)), [],
                                               start, start + timedelta(hours=6, minutes=15), expl, event_date=ev,
                                               source=SOURCE)
            if a is not None and n_clients is not None and a.clients_count != n_clients:
                a.clients_count = n_clients
                db.commit()
            key = {"created": "created", "updated_score": "updated", "deduplicated": "deduplicated"}.get(action, "suppressed")
            out[key] += 1
    return out


def after_cycle(platform, day: date, brief: dict) -> dict:
    """Daily hook (real days only — the briefing's cases). Never fails the cycle."""
    cases = brief.get("cases") or []
    if not cases:
        return {"cases": 0}
    try:
        from app.db.session import SessionLocal
        db = SessionLocal()
        try:
            return promote_cases(db, platform, day, cases)
        finally:
            db.close()
    except Exception as e:
        logger.warning("EOD case → alert promotion skipped for %s: %s", day, e)
        return {"error": str(e)}
