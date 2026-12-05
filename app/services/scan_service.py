"""
Scan service — real-time manipulation detection (moved out of app/api/live_detect.py).

The in-process scan lock lives here, so the HTTP API, the desktop app and
the scheduler share it: only one watchlist scan runs per process. Across
processes, scheduled scans are serialised by the lease in app/scheduler.py.

Dedup rule (Phase 1):
  Alerts are keyed on (instrument_id, pattern_type, event_date).
  event_date = the trading date the anomaly refers to (IST date, closed session).
  On re-detection: UPDATE last_seen_at and occurrences; never INSERT duplicate.
  window_start / window_end = 09:15–15:30 IST of event_date (kept for compatibility).

Rate-limit strategy (Fyers Standard plan = 5 req/sec):
  • ONE batch quotes call for all symbols  (1 request total)
  • Per-symbol history calls with 0.25 s sleep (≤4/sec)
  • Circuit-breaker in FyersMarketDataAdapter absorbs bursts
"""

import json
import logging
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pytz
from sqlalchemy.orm import Session

from app.db.models import Alert, AlertMarketData, ForecastWatch, Instrument, InstrumentType, ScanRun
from app.workers.detection_worker import build_fyers_symbol, is_failure, run_detection_for_symbol
from app.alerts.manager import create_or_update_alert
from data.ingest.market_data import live_source

logger = logging.getLogger(__name__)

IST = pytz.timezone("Asia/Kolkata")

# ---------------------------------------------------------------------------
# Scan state  (in-process; source-of-truth is scan_runs table)
# ---------------------------------------------------------------------------
_lock = threading.Lock()          # guards _state
_scan_lock = threading.Lock()     # held for the whole duration of a watchlist scan
_state: Dict[str, Any] = {
    "timestamp": None, "symbols_scanned": 0, "alerts_generated": 0,
    "detections": [], "running": False, "error": None,
}

# Prioritised scan watchlist — market-cap weighted, indices first
SCAN_WATCHLIST = [
    ("NIFTY50",    "INDEX"),  ("BANKNIFTY",  "INDEX"),  ("FINNIFTY",   "INDEX"),
    ("RELIANCE",   "EQUITY"), ("TCS",        "EQUITY"), ("HDFCBANK",   "EQUITY"),
    ("ICICIBANK",  "EQUITY"), ("INFY",       "EQUITY"), ("HINDUNILVR", "EQUITY"),
    ("ITC",        "EQUITY"), ("SBIN",       "EQUITY"), ("BHARTIARTL", "EQUITY"),
    ("KOTAKBANK",  "EQUITY"), ("LT",         "EQUITY"), ("AXISBANK",   "EQUITY"),
    ("BAJFINANCE", "EQUITY"), ("HCLTECH",    "EQUITY"), ("ASIANPAINT", "EQUITY"),
    ("MARUTI",     "EQUITY"), ("YESBANK",    "EQUITY"), ("ADANIENT",   "EQUITY"),
    ("TATASTEEL",  "EQUITY"), ("JSWSTEEL",   "EQUITY"), ("VEDL",       "EQUITY"),
    ("ZOMATO",     "EQUITY"), ("TATAMOTORS", "EQUITY"),
]



MAX_FORECAST_STOCKS = 10


def forecast_stocks(db: Session) -> List[Dict]:
    """Stocks a person added from the risk forecast, oldest first."""
    return [{"symbol": w.symbol, "source": "forecast", "added_by": w.added_by, "added_at": w.added_at.isoformat(timespec="minutes")}
            for w in db.query(ForecastWatch).order_by(ForecastWatch.added_at, ForecastWatch.symbol)]


def scan_list(db: Session, limit: Optional[int] = None) -> List[tuple]:
    """The fixed scan watchlist (its first `limit` symbols) plus the stocks added from the risk forecast."""
    return SCAN_WATCHLIST[:limit] + [(w["symbol"], "EQUITY") for w in forecast_stocks(db)]


def add_forecast_stock(db: Session, symbol: str, who: str) -> str:
    """Only ever called after a person confirmed this one stock."""
    from app.platform.profile import get_platform
    from app.services.eod_alert_service import _instrument
    ms = get_platform().market_store
    days = ms.dates("forecast")[-1:]
    if not days or symbol not in set(ms.read("forecast", days[0], days[0], columns=["symbol"])["symbol"]):
        raise ValueError(f"{symbol} is not in the latest risk forecast.")
    if symbol in {s for s, _ in scan_list(db)}:
        raise ValueError(f"{symbol} is already in the scan watchlist.")
    if db.query(ForecastWatch).count() >= MAX_FORECAST_STOCKS:
        raise ValueError(f"At most {MAX_FORECAST_STOCKS} stocks can be added from the forecast. Remove one in Watchlist first.")
    _instrument(db, symbol, None)                     # the scan skips stocks without an instrument
    db.add(ForecastWatch(symbol=symbol, added_by=who))
    _log_forecast_stock(db, "add", symbol, who)
    return f"{symbol} added to the scan watchlist."


def remove_forecast_stock(db: Session, symbol: str, who: str) -> str:
    row = db.get(ForecastWatch, symbol)
    if row is not None:
        db.delete(row)
        _log_forecast_stock(db, "remove", symbol, who)
    return f"{symbol} removed from the scan watchlist."


def _log_forecast_stock(db: Session, what: str, symbol: str, who: str) -> None:
    from app.security.access_log import log_evidence_access
    log_evidence_access(db, f"scan {what}:{symbol}"[:36], who, False, 0)      # commits the change together with its log row


def _detect(db, inst, source, *args, **kwargs):
    """
    Run the detectors for one instrument with its threshold segment (adapted thresholds apply only after
    human approval, or in auto mode) and store any near-misses (never alerts). Detection is otherwise unchanged.
    """
    from app.detection.threshold_registry import segment_context
    from app.services import threshold_service
    from app.workers.detection_worker import capture_near_misses
    seg = threshold_service.segment_of(inst)
    with segment_context(seg), capture_near_misses() as near:
        out = run_detection_for_symbol(*args, **kwargs)
    source = live_source(args[2] if len(args) > 2 else None, "history", source)   # live_upstox if Upstox served the candles
    if near:
        try:
            threshold_service.log_near_misses(db, inst, near, source)
        except Exception as e:      # near-miss logging must never break a scan
            db.rollback()
            logger.warning("Near-miss logging failed for %s: %s", inst.symbol, e)
    return out

def _get_adapter():
    """Fyers, plus Upstox when its token is set, routed per data type (data/ingest/market_data.py)."""
    try:
        from data.ingest.market_data import get_router
        return get_router()
    except Exception as e:
        logger.error("Market-data adapter init failed: %s", e)
        return None


CAS_WINDOW = ((15, 15), (15, 40))       # IST: closing auction 15:20–~15:30 for eligible stocks (from 3 Aug 2026)


def _closing_auction(db: Session, adapter, fyers_syms: List[str], scan_id: str, now_ist: datetime) -> int:
    """Store Upstox's closing-auction indicative values for the scanned stocks during the auction. Never fails a scan."""
    from app.db.models import ClosingAuctionSnapshot
    from data.ingest.market_data import MarketDataRouter
    up = adapter.providers.get("upstox") if isinstance(adapter, MarketDataRouter) else None
    if up is None or not (CAS_WINDOW[0] <= (now_ist.hour, now_ist.minute) <= CAS_WINDOW[1]):
        return 0
    try:
        quotes = [q for q in up.get_quotes_normalized([s for s in fyers_syms if s.endswith("-EQ")])
                  if q.get("closing_auction")]
        for q in quotes:
            c = q["closing_auction"]
            db.add(ClosingAuctionSnapshot(
                scan_run_id=scan_id, symbol=q["symbol"].split(":")[-1].rsplit("-", 1)[0],
                captured_at=now_ist.replace(tzinfo=None), ltp=q.get("ltp"), prev_close=q.get("prev_close"),
                **{k: c.get(k) for k in ("indicative_equilibrium_price", "indicative_equilibrium_quantity",
                                         "indicative_imbalance_quantity_total", "indicative_imbalance_quantity_market",
                                         "reference_price")}))
        db.commit()
        return len(quotes)
    except Exception as e:
        db.rollback()
        logger.warning("Closing-auction snapshot skipped: %s", e)
        return 0


# ---------------------------------------------------------------------------
# Alert persistence with proper dedup
# ---------------------------------------------------------------------------

def _event_window(event_date: date) -> Tuple[datetime, datetime]:
    """Return (window_start, window_end) = 09:15–15:30 IST for the given date."""
    ist_start = IST.localize(datetime(event_date.year, event_date.month, event_date.day, 9, 15))
    ist_end   = IST.localize(datetime(event_date.year, event_date.month, event_date.day, 15, 30))
    return ist_start.astimezone(pytz.utc).replace(tzinfo=None), \
           ist_end.astimezone(pytz.utc).replace(tzinfo=None)


def _persist_or_update(db: Session, instrument: Instrument, det: Dict,
                       source: str = "live_fyers") -> Tuple[Optional[Alert], bool]:
    """(alert, is_new): see _persist."""
    alert, action = _persist(db, instrument, det, source)
    return alert, action == "created"


def _persist(
    db: Session,
    instrument: Instrument,
    det: Dict,
    source: str = "live_fyers",
) -> Tuple[Optional[Alert], str]:
    """
    Insert a new Alert or update an existing one for the same event_date.

    Delegates to create_or_update_alert() (app/alerts/manager.py) for the
    shared insertion/dedup logic (R3-F: single insert path).

    Returns (alert_object, action): created | updated_score | deduplicated | suppressed | refused_synthetic
    """
    event_date: date = det.get("event_date") or date.today()
    w_start, w_end   = _event_window(event_date)

    explanation = det.get("explanation") or "Unusual activity — statistical outlier detected."

    alert, action = create_or_update_alert(
        db=db,
        instrument=instrument,
        pattern_type=det["pattern_type"],
        score=det["score"],
        severity=det["severity"],
        accounts_involved=det.get("accounts_involved", []),
        window_start=w_start,
        window_end=w_end,
        explanation=explanation,
        event_date=event_date,
        ml_anomaly_score=det.get("ml_anomaly_score"),
        score_method=det.get("score_method", "rule_only"),
        source=source,
    )

    if alert is None:
        # Suppressed (below TIER_1_SCORE)
        return None, action

    # Update live-detection-specific fields that manager doesn't set
    if action not in ("suppressed", "deduplicated"):
        try:
            alert.last_seen_at = datetime.utcnow()
            if det.get("market_data"):
                db.add(AlertMarketData(alert_id=alert.id, payload=_jsonable(det["market_data"])))
            db.commit()
            db.refresh(alert)
        except Exception as e:
            db.rollback()
            logger.error("Alert post-create update failed: %s", e)

    return alert, action


def _jsonable(payload: Dict) -> Dict:
    return json.loads(json.dumps(payload, default=str))


# ---------------------------------------------------------------------------
# Core scan runner
# ---------------------------------------------------------------------------

def _run_scan(
    db: Session,
    symbols: List[tuple],
    mode: str = "manual",
    source: str = "live_fyers",
) -> Dict:
    """
    Run detection for a list of symbols.  Writes a ScanRun row to the DB.

    Returns summary dict. Never raises — catches all errors and records them.
    """
    scan_id    = str(uuid.uuid4())
    started_at = datetime.utcnow()
    scan_run   = ScanRun(
        id=scan_id,
        started_at=started_at,
        mode=mode,
        status="running",
        symbols_scanned=0,
        symbols_failed=0,
        detections=0,
        alerts_created=0,
        alerts_updated=0,
    )
    db.add(scan_run)
    try:
        db.commit()
    except Exception:
        db.rollback()
    try:      # approved adapted thresholds (another process may have approved one)
        from app.services import threshold_service
        threshold_service.refresh(db)
    except Exception as e:
        db.rollback()
        logger.warning("Adapted thresholds not refreshed (base values stay in use): %s", e)

    adapter = _get_adapter()
    if not adapter:
        _finish_scan(db, scan_run, "skipped", "Fyers adapter unavailable — check token", started_at)
        return {
            "scan_id": scan_id,
            "error": "Fyers adapter unavailable — check token",
            "detections": [],
            "symbols_scanned": 0,
            "symbols_failed": 0,
            "alerts_created": 0,
            "alerts_updated": 0,
            "status": "skipped",
        }

    summaries   : List[Dict] = []
    skipped     : List[str]  = []
    alerts_n    = 0
    alerts_upd  = 0
    scanned     = 0
    failed      = 0
    data_as_of  = None

    # ── Step 1: Batch quotes — ONE call for all non-FUTURE symbols ────────
    # FUTURE symbols require expiry resolution (not implemented here);
    # they are logged as skipped rather than silently broken.
    tradeable = []
    for sym, itype in symbols:
        fsym = build_fyers_symbol(sym, itype)
        if not fsym:
            skipped.append(f"{sym}: skipped — FUTURE contract expiry not resolved (see detection_worker.py)")
            logger.warning("FUTURE contract not resolved for %s — skipped", sym)
            continue
        tradeable.append((sym, itype, fsym))

    fyers_syms = [fsym for _, _, fsym in tradeable]
    quote_map: Dict[str, Dict] = {}
    if fyers_syms:
        try:
            all_quotes = adapter.get_quotes_normalized(fyers_syms)
            quote_map  = {q.get("symbol", ""): q for q in all_quotes}
        except Exception as e:
            logger.error("Batch quotes failed: %s", e)

    # ── Step 2: Per-symbol history + detection ────────────────────────────
    for sym, itype, fsym in tradeable:
        inst = db.query(Instrument).filter(
            Instrument.symbol == sym, Instrument.exchange == "NSE"
        ).first()
        if not inst:
            skipped.append(f"{sym}: not in DB")
            continue

        try:
            dets, skip_reason = _detect(db, inst, source, sym, fsym, adapter, itype, cached_quote=quote_map.get(fsym))
            sym_source = live_source(adapter, "history", source)
            if is_failure(skip_reason):
                failed += 1
            else:
                scanned += 1

            if skip_reason:
                skipped.append(f"{sym}: {skip_reason}")
                logger.info("Skipped %s: %s", sym, skip_reason)
                continue

            for d in dets:
                a, action = _persist(db, inst, d, source=sym_source)
                is_new = action == "created"
                alerts_n += is_new
                alerts_upd += action == "updated_score"
                if a and d.get("event_date"):
                    if data_as_of is None or d["event_date"] > (data_as_of.date() if hasattr(data_as_of, 'date') else data_as_of):
                        data_as_of = datetime.combine(d["event_date"], datetime.min.time())
                summaries.append({
                    "symbol": sym,
                    "pattern": d["pattern_type"],
                    "severity": d["severity"],
                    "score": d["score"],
                    "event_date": str(d.get("event_date", "")),
                    "new_alert": is_new,
                    "occurrences": a.occurrences if a else 1,
                    "explanation_short": d["explanation"][:300],
                })

        except Exception as e:
            failed += 1
            logger.error("Scan error %s: %s", sym, e)
            skipped.append(f"{sym}: unexpected error — {e}")

        # Rate-limit: ≤3 history calls/sec (safely under Fyers Standard plan 5 req/sec limit)
        time.sleep(0.35)

    # ── Step 3: Derivative detectors (Phase 3) ─────────────────────────────
    # Run OI concentration, OI-IV decoupling, option pinning, basis distortion
    # for NIFTY50/BANKNIFTY/FINNIFTY using the full app/detection/ detector set.
    deriv_stats: Dict = {"basis_checks": 0}
    try:
        from app.detection import near_miss
        from app.detection.fyers_adapters import run_derivative_detectors
        with near_miss.capture() as deriv_near:
            deriv_dets = run_derivative_detectors(adapter, db, scan_run_id=scan_id, stats=deriv_stats)
        if deriv_near:
            try:      # derivative near-misses (never alerts), tagged with this scan's data source
                from app.services import threshold_service
                threshold_service.log_symbol_near_misses(db, deriv_near, source=source)
            except Exception as e:
                db.rollback()
                logger.warning("Derivative near-miss logging failed: %s", e)
        for d in deriv_dets:
            # Derivative detections are keyed to the index instrument in DB
            sym_key = d.get("underlying", "")
            inst = db.query(Instrument).filter(
                Instrument.symbol == sym_key, Instrument.exchange == "NSE"
            ).first()
            if not inst:
                skipped.append(f"{sym_key}: instrument not in DB (derivative detection)")
                continue
            a, action = _persist(db, inst, d, source=d.get("source", source) if source == "live_fyers" else source)
            is_new = action == "created"
            alerts_n += is_new
            alerts_upd += action == "updated_score"
            summaries.append({
                "symbol": sym_key,
                "pattern": d["pattern_type"],
                "severity": d["severity"],
                "score": d["score"],
                "event_date": str(d.get("event_date", "")),
                "new_alert": is_new,
                "occurrences": a.occurrences if a else 1,
                "explanation_short": d["explanation"][:300],
                "detector_type": "derivative",
            })
    except Exception as e:
        logger.error("Derivative detector step failed: %s", e, exc_info=True)
        skipped.append(f"derivative_detectors: error — {e}")

    cas_rows = _closing_auction(db, adapter, fyers_syms, scan_id, datetime.now(IST))
    from data.ingest.market_data import MarketDataRouter
    routed = isinstance(adapter, MarketDataRouter)          # tests pass plain fakes
    check = adapter.cross_check(fyers_syms) if routed else None
    served = adapter.take_served() if routed else None
    if check and check["quality"] == "degraded":
        logger.warning("Scan %s: providers disagree: %s", scan_id, check["detail"])

    status = "ok" if not failed else "degraded" if scanned else "failed"
    error = f"{failed} of {failed + scanned} symbols could not be checked" if failed else None
    if error:
        logger.error("Scan %s: %s", status, error)
    _finish_scan(
        db, scan_run, status, error, started_at,
        basis_checks=deriv_stats["basis_checks"],
        symbols_scanned=scanned,
        symbols_failed=failed,
        detections=len(summaries),
        alerts_created=alerts_n,
        alerts_updated=alerts_upd,
        data_as_of=data_as_of,
        providers=json.dumps(served) if served else None,
        data_quality=check["quality"] if check else None,
        data_quality_detail=(check["detail"][:1024] if check else None),
    )

    return {
        "scan_id": scan_id,
        "symbols_scanned": scanned,
        "symbols_failed": failed,
        "alerts_created": alerts_n,
        "alerts_updated": alerts_upd,
        "detections": summaries,
        "skipped": skipped,
        "error": error,
        "status": status,
        "basis_checks": deriv_stats["basis_checks"],
        "providers": served,
        "data_quality": check,
        "closing_auction_rows": cas_rows,
    }


def _finish_scan(
    db: Session,
    scan_run: ScanRun,
    status: str,
    error_summary: Optional[str],
    started_at: datetime,
    **kwargs,
) -> None:
    """Update the ScanRun row with final results."""
    try:
        scan_run.finished_at     = datetime.utcnow()
        scan_run.status          = status
        scan_run.error_summary   = error_summary
        for k, v in kwargs.items():
            if hasattr(scan_run, k):
                setattr(scan_run, k, v)
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error("ScanRun update failed: %s", e)


# ---------------------------------------------------------------------------
# Public service functions (plain dicts out — never ORM rows)
# ---------------------------------------------------------------------------

DATA_NOTE = (
    "Signals derived from Fyers daily OHLCV (last N sessions). "
    "Only completed (closed) sessions are evaluated — no partial intraday bars. "
    "Dedup key: (instrument, pattern, event_date). "
    "All thresholds are UNVALIDATED_HEURISTIC — see /api/system/detector-status."
)


def is_scan_running() -> bool:
    with _lock:
        return _state["running"]


def run_watchlist_scan(
    db: Session,
    symbols: Optional[List[tuple]] = None,
    mode: str = "manual",
    source: str = "live_fyers",
) -> Dict:
    """
    Scan the watchlist (or `symbols`). One scan at a time:
      - within this process: _scan_lock (API "Scan now", desktop, scheduler);
      - across processes: the scheduler_lock lease. A manual scan takes it as a
        short-lived lease and releases it when done; if another process holds
        it, the scan is refused with "Scan already running in <owner>".
    A scheduled scan already holds the lease, so it keeps it afterwards.
    """
    from app import scheduler as sched

    if not _scan_lock.acquire(blocking=False):
        with _lock:
            return {"status": "already_running", "last_scan": _state["timestamp"],
                    "message": "Scan already running in this process"}
    held_before = False
    try:
        info = sched.lease_info(db)
        held_before = info["ours"] and info["fresh"]
        if not sched.acquire_lease(db):
            owner = sched.lease_info(db)["owner"]
            _scan_lock.release()
            return {"status": "already_running", "owner": owner,
                    "message": f"Scan already running in {owner}"}
    except Exception:
        _scan_lock.release()
        raise
    try:
        with _lock:
            _state["running"] = True
            _state["error"] = None
        try:
            result = _run_scan(db, symbols if symbols is not None else scan_list(db), mode=mode, source=source)
        except Exception as e:
            with _lock:
                _state["error"] = str(e)
            logger.error("Scan top-level error: %s", e, exc_info=True)
            return {"status": "error", "error": str(e)}
        with _lock:
            _state.update({
                "timestamp":        datetime.utcnow().isoformat() + "Z",
                "symbols_scanned":  result["symbols_scanned"],
                "alerts_generated": result["alerts_created"],
                "detections":       result["detections"],
                "error":            result.get("error"),
            })
            timestamp = _state["timestamp"]
        return {
            "status": "complete",
            "scan_id": result["scan_id"],
            "timestamp": timestamp,
            "symbols_scanned": result["symbols_scanned"],
            "symbols_failed": result.get("symbols_failed", 0),
            "alerts_created": result["alerts_created"],
            "alerts_updated": result["alerts_updated"],
            "detections": result["detections"],
            "skipped": result.get("skipped", []),
            "scan_status": result.get("status"),
            "error": result.get("error"),
            "data_note": DATA_NOTE,
        }
    finally:
        with _lock:
            _state["running"] = False
        try:
            if not held_before:
                sched.release_lease(db)  # short-lived manual lease
        finally:
            _scan_lock.release()


def _run_to_dict(r: ScanRun) -> Dict:
    return {
        "id": r.id,
        "started_at": r.started_at.isoformat() + "Z" if r.started_at else None,
        "finished_at": r.finished_at.isoformat() + "Z" if r.finished_at else None,
        "mode": r.mode,
        "status": r.status,
        "symbols_scanned": r.symbols_scanned,
        "symbols_failed": r.symbols_failed,
        "basis_checks": r.basis_checks,
        "detections": r.detections,
        "alerts_created": r.alerts_created,
        "alerts_updated": r.alerts_updated,
        "error_summary": r.error_summary,
        "data_as_of": r.data_as_of.isoformat() + "Z" if r.data_as_of else None,
        "providers": json.loads(r.providers) if r.providers else None,
        "data_quality": r.data_quality,
        "data_quality_detail": r.data_quality_detail,
    }


def scan_status(db: Session) -> Dict:
    """Last scan summary (most recent ScanRun row, any mode) + in-process running flag."""
    last_run = db.query(ScanRun).order_by(ScanRun.started_at.desc()).first()
    running = is_scan_running()
    if last_run is None:
        return {
            "running": running,
            "last_scan": None,
            "message": "No scan has been run yet. Trigger /api/live/scan or wait for scheduler.",
        }
    out = _run_to_dict(last_run)
    out["scan_id"] = out.pop("id")
    return {"running": running, **out}


def scan_runs(db: Session, limit: int = 20) -> Dict:
    """Recent scan_runs rows — the full scheduler activity log."""
    runs = db.query(ScanRun).order_by(ScanRun.started_at.desc()).limit(limit).all()
    return {"total": len(runs), "runs": [_run_to_dict(r) for r in runs]}


def scan_symbol(db: Session, symbol: str) -> Dict:
    """On-demand scan for a single symbol."""
    symbol = symbol.upper().strip()
    inst = db.query(Instrument).filter(
        Instrument.symbol == symbol, Instrument.exchange == "NSE"
    ).first()
    if not inst:
        return {"error": f"{symbol} not found in DB"}

    itype = inst.instrument_type.value.upper()
    fsym = build_fyers_symbol(symbol, itype)
    if not fsym:
        return {
            "error": f"{symbol} is a FUTURE — expiry resolution not implemented. "
                     "Skipped rather than using an expired contract."
        }

    adapter = _get_adapter()
    if not adapter:
        return {"error": "Fyers adapter unavailable"}

    try:
        dets, skip_reason = _detect(db, inst, "live_fyers", symbol, fsym, adapter, itype)
        source = live_source(adapter, "history")
        if skip_reason:
            return {"symbol": symbol, "skipped": True, "reason": skip_reason}

        created = updated = 0
        result_dets = []
        for d in dets:
            a, action = _persist(db, inst, d, source=source)
            is_new = action == "created"
            created += is_new
            updated += action == "updated_score"
            result_dets.append({
                **{k: v for k, v in d.items() if k != "market_data"},
                "event_date": str(d.get("event_date", "")),
                "new_alert": is_new,
                "occurrences": a.occurrences if a else 1,
            })

        return {
            "symbol": symbol,
            "fyers_symbol": fsym,
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "detections_found": len(dets),
            "alerts_created": created,
            "alerts_updated": updated,
            "detections": result_dets,
        }
    except Exception as e:
        return {"error": str(e), "symbol": symbol}


def heatmap(db: Session) -> Dict:
    """Latest alert score per equity/index instrument, highest first."""
    insts = db.query(Instrument).filter(
        Instrument.instrument_type.in_([InstrumentType.EQUITY, InstrumentType.INDEX])
    ).all()

    rows = []
    for inst in insts:
        latest = (
            db.query(Alert)
            .filter(Alert.instrument_id == inst.id)
            .order_by(Alert.detected_at.desc())
            .first()
        )
        rows.append({
            "symbol": inst.symbol,
            "exchange": inst.exchange,
            "instrument_type": inst.instrument_type.value,
            "anomaly_score": round(latest.score, 3) if latest else 0.0,
            "severity": latest.severity if latest else "none",
            "pattern": latest.pattern_type if latest else None,
            "alert_id": latest.id if latest else None,
            "last_detected": (latest.detected_at.isoformat() + "Z") if latest else None,
            "event_date": str(latest.event_date) if latest and latest.event_date else None,
            "occurrences": latest.occurrences if latest else 0,
            "source": latest.source if latest else None,
        })

    rows.sort(key=lambda x: x["anomaly_score"], reverse=True)
    return {
        "instruments": rows,
        "total": len(rows),
        "flagged": sum(1 for r in rows if r["anomaly_score"] > 0),
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }
