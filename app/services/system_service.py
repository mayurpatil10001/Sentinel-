"""
System service (moved out of app/api/system.py):
GET /api/system/data-sources       — real circuit-breaker state per ingest source
GET /api/system/detector-status    — real thresholds + validation status per detector
GET /api/system/engineering-health — real test/stress numbers (from persisted JSON)
"""
import json
import pathlib
from datetime import timezone
from typing import Optional, Any

# ── Real circuit breaker singletons ──────────────────────────────────────────
# These are module-level objects in data.ingest.resilience — their .state,
# .consecutive_failures, and .last_success_ts reflect REAL in-process state.
from data.ingest.resilience import (
    bhavcopy_circuit,
    delivery_circuit,
    bulk_deals_circuit,
    option_chain_circuit,
)

# ── Real detector threshold constants ─────────────────────────────────────────
# Imported directly from each detector module so they CANNOT drift out of sync
# with the actual running detection logic.
from app.detection.spoofing import (
    MIN_CANCEL_RATIO,
    MIN_SIZE_MULTIPLE,
    MIN_PRICE_IMPACT_PCT,
)
from app.detection.circular_trading import (
    MAX_CYCLE_LENGTH,
    NET_POSITION_THRESHOLD,
    MIN_VOLUME_MULTIPLE,
    WINDOW_MINUTES as CT_WINDOW_MINUTES,
)
from app.detection.coordinated_pump import MIN_COORDINATING_ACCOUNTS, VOLUME_SPIKE_MULTIPLE
from app.detection.oi_manipulation import (
    OI_CONCENTRATION_THRESHOLD,
    OI_VELOCITY_THRESHOLD,
    OI_IV_DECOUPLING_THRESHOLD,
)
from app.detection.basis_distortion import BASIS_DEVIATION_THRESHOLD
from app.detection.option_pinning import (
    PIN_DISTANCE_THRESHOLD,
    PIN_EXPIRY_DAYS_THRESHOLD,
    PIN_OI_DOMINANCE_THRESHOLD,
)

from app.detection.threshold_registry import api_view as _registry_api_view

# Path to persisted engineering health JSON (written by dashboard/scripts/run_and_save_health.py)
_DASHBOARD_DATA = pathlib.Path(__file__).parent.parent.parent / "dashboard" / "data"
_DETECTOR_STATUS_FILE = _DASHBOARD_DATA / "detector_status.json"


# ── /api/system/data-sources ──────────────────────────────────────────────────

def _last_ok_scan_ts():
    """End time (unix ts) of the latest scan that fetched data from Fyers, or None (another process may have
    made the calls, so the in-process circuit breaker alone can't tell)."""
    try:
        from app.db.models import ScanRun
        from app.db.session import SessionLocal
        db = SessionLocal()
        try:
            r = (db.query(ScanRun).filter(ScanRun.status == "ok", ScanRun.symbols_scanned > 0,
                                          ScanRun.finished_at.isnot(None))
                 .order_by(ScanRun.finished_at.desc()).first())
            return r.finished_at.replace(tzinfo=timezone.utc).timestamp() if r else None
        finally:
            db.close()
    except Exception:
        return None


def data_sources() -> dict:
    """
    Real-time status of every ingest source.
    Circuit breaker state is read from the live module-level singleton objects.
    last_success_ts is set by each circuit breaker's on_success() call.

    No static placeholders — if a circuit breaker is OPEN, this says so.
    """
    def cb_info(cb, label: str, description: str) -> dict:
        last_ts = getattr(cb, "last_success_ts", None)
        return {
            "source": label,
            "description": description,
            "circuit_state": cb.state,                        # "CLOSED" | "OPEN" | "HALF_OPEN"
            "consecutive_failures": cb.consecutive_failures,
            "failure_threshold": cb.failure_threshold,
            "cooldown_seconds": cb.cooldown_seconds,
            "last_successful_fetch": last_ts,                 # float unix ts or None
            "degraded": cb.state != "CLOSED",
        }

    sources = [
        cb_info(bhavcopy_circuit,     "NSE Bhavcopy",          "Daily OHLCV + volume data from archives.nseindia.com"),
        cb_info(delivery_circuit,     "NSE Delivery Positions", "Supplementary .dat delivery position file (known-unreliable)"),
        cb_info(bulk_deals_circuit,   "NSE Bulk Deals",         "Bulk/block deal disclosures"),
        cb_info(option_chain_circuit, "NSE Option Chain",       "Live option chain OI + Greeks (market-hours only)"),
    ]

    # ── Fyers API v3 — LIVE integration ──────────────────────────────────────
    # Reports real token validity and circuit breaker state from the live adapter.
    try:
        from data.ingest.fyers_stream import get_fyers_adapter
        fyers_status = get_fyers_adapter().get_connection_status()
        sources.append({
            "source": "Fyers API v3",
            "description": (
                "Live intraday quotes, market depth, option chain, historical OHLCV "
                "(single-account order data only — not market-wide order book)"
            ),
            "circuit_state": fyers_status.get("circuit_state", "UNKNOWN"),
            "consecutive_failures": fyers_status.get("circuit_failures"),
            "failure_threshold": 5,
            "cooldown_seconds": 30,
            "last_successful_fetch": fyers_status.get("last_success_ts") or _last_ok_scan_ts(),
            "degraded": not fyers_status.get("token_valid", False),
            "token_valid": fyers_status.get("token_valid", False),
            "token_date": fyers_status.get("token_date"),
            "app_id": fyers_status.get("app_id"),
            "note": (
                "Token valid today" if fyers_status.get("token_valid")
                else "Token missing or stale — call POST /api/live/authenticate to reconnect"
            ),
        })
    except Exception as fyers_exc:
        sources.append({
            "source": "Fyers API v3",
            "description": "Live market data (quotes, depth, option chain)",
            "circuit_state": "ERROR",
            "degraded": True,
            "note": f"Could not load Fyers adapter: {fyers_exc}",
        })

    sources.append(_upstox_row())

    # Breeze + Kite: legacy stubs, not circuit-breaker-integrated
    sources.append({
        "source": "Breeze API (ICICI)",
        "description": "Historical options OI via broker API",
        "circuit_state": "NOT_INTEGRATED",
        "consecutive_failures": None,
        "failure_threshold": None,
        "cooldown_seconds": None,
        "last_successful_fetch": None,
        "degraded": True,
        "note": "Breeze API integration present in broker_order_stream.py but not yet "
                "wrapped in a circuit breaker singleton.",
    })
    sources.append({
        "source": "Kite Connect (Zerodha)",
        "description": "Live market depth + candles via broker API",
        "circuit_state": "NOT_INTEGRATED",
        "consecutive_failures": None,
        "failure_threshold": None,
        "cooldown_seconds": None,
        "last_successful_fetch": None,
        "degraded": True,
        "note": "Kite integration present in broker_order_stream.py but not yet "
                "wrapped in a circuit breaker singleton.",
    })

    any_degraded = any(s["degraded"] for s in sources if s["circuit_state"] != "NOT_INTEGRATED")
    return {
        "overall_health": "degraded" if any_degraded else "ok",
        "sources": sources,
        "note": "Circuit state is read from in-process module-level CircuitBreaker singletons "
                "(data.ingest.resilience). State is correct for single-process deployments; "
                "multi-process (gunicorn) would require shared state (Redis).",
    }


def _upstox_row() -> dict:
    """Upstox (second provider): token expiry with a warning 30 days ahead; the token itself is never included."""
    from data.ingest import upstox
    from data.ingest.market_data import MarketDataRouter, get_upstox_adapter, preferred
    if not upstox.token():
        return {"source": "Upstox API", "description": "Second market-data provider (read-only Analytics Token)",
                "circuit_state": "NOT_INTEGRATED", "consecutive_failures": None, "failure_threshold": None,
                "cooldown_seconds": None, "last_successful_fetch": None, "degraded": True,
                "note": f"Not configured: add {upstox.TOKEN_ENV} to .env (or %APPDATA%/Nirikshak/.env)."}
    s = get_upstox_adapter().get_connection_status()
    order = MarketDataRouter({}).order          # routing only: no provider is called
    first = ", ".join(k for k in ("quotes", "option_chain", "history", "intraday", "expired", "instruments")
                      if order(k)[:1] == ["upstox"])
    chosen = "Chosen in Settings. " if preferred() == "upstox" else ""
    exp = s["token_expires"]
    expiry = (f"Token expires {exp} ({s['days_left']} days)" + (" — renew it in Upstox Developer Apps" if
              s["expiry_warning"] else "") if exp else f"Token expiry unknown: set {upstox.EXPIRY_ENV}=YYYY-MM-DD")
    return {"source": "Upstox API", "description": f"{chosen}Market-data provider; first for: {first or 'nothing'}",
            "circuit_state": s["circuit_state"], "consecutive_failures": s["circuit_failures"],
            "failure_threshold": 5, "cooldown_seconds": 30, "last_successful_fetch": s["last_success_ts"],
            "degraded": s["circuit_state"] != "CLOSED" or bool(s["expiry_warning"]),
            "token_expires": exp, "expiry_warning": s["expiry_warning"], "failures_total": s["failures_total"],
            "note": expiry + (f". Last error: {s['last_error']}" if s["last_error"] else "")}


# ── /api/system/detector-status ───────────────────────────────────────────────

def _reg_get(name: str):
    from app.detection import threshold_registry
    return threshold_registry.get(name)


def detector_status() -> dict:
    """
    Real threshold values + validation status for all detectors (live, end-of-day, synthetic-only).
    Thresholds are imported directly from each detector module —
    they cannot drift out of sync with actual running logic.
    Validation status is read from dashboard/data/detector_status.json
    (maintained after each backtest run).
    """
    # Read validation status override file if present
    extra: dict[str, Any] = {}
    if _DETECTOR_STATUS_FILE.exists():
        try:
            extra = json.loads(_DETECTOR_STATUS_FILE.read_text(encoding="utf-8"))
        except Exception:
            extra = {}

    def vstatus(det_id: str) -> dict:
        """Read per-detector validation status from file, or return known defaults."""
        if det_id in extra:
            return extra[det_id]
        # Default: reflect actual knowledge from backtest/REPORT.md
        # 0 of 6 detectors have been tested against confirmed manipulation.
        # All 5 large-cap NSE symbols returned 0.0% FP (negative control only).
        return {
            "validated_against_real_manipulation": False,
            "negative_control_tested": det_id in {
                "spoofing", "circular_trading", "coordinated_pump"
            },
            "negative_control_note": (
                "0.0% FP on 90 real NSE trading days (5 large-cap equities) "
                "if negative_control_tested=True, else not tested (F&O detectors require "
                "option chain OI data not available in public NSE archives)."
            ),
            "backtest_verdict": "UNTESTABLE — no confirmed manipulation case was testable "
                                "with publicly available Indian market data.",
        }

    detectors = [
        # ── Detectors requiring order/account-level data (NOT available via broker API) ──
        {
            "id": "spoofing",
            "file": "app/detection/spoofing.py",
            "description": "Cancel-heavy order layering with price impact",
            "data_availability": "NOT_ACTIVE",
            "data_note": (
                "Requires order/account-level data — not available via broker API. "
                "Needs full order-lifecycle feed (place → modify → cancel → execute) "
                "for ALL market participants, not just this account. "
                "This detector is INACTIVE and must NOT be counted as running."
            ),
            "thresholds": {
                "MIN_CANCEL_RATIO": MIN_CANCEL_RATIO,
                "MIN_SIZE_MULTIPLE": MIN_SIZE_MULTIPLE,
                "MIN_PRICE_IMPACT_PCT": MIN_PRICE_IMPACT_PCT,
            },
            "threshold_labels": "HEURISTIC — not validated against real manipulation distributions",
            **vstatus("spoofing"),
        },
        {
            "id": "circular_trading",
            "file": "app/detection/circular_trading.py",
            "description": "Account-ring cycle detection via directed graph",
            "data_availability": "NOT_ACTIVE",
            "data_note": (
                "Requires order/account-level data — not available via broker API. "
                "Needs trade-level data (buyer account ID, seller account ID per trade) "
                "for ALL participants. Only available via exchange/SEBI-level data feed. "
                "This detector is INACTIVE and must NOT be counted as running."
            ),
            "thresholds": {
                "MAX_CYCLE_LENGTH": MAX_CYCLE_LENGTH,
                "NET_POSITION_THRESHOLD": NET_POSITION_THRESHOLD,
                "MIN_VOLUME_MULTIPLE": MIN_VOLUME_MULTIPLE,
                "WINDOW_MINUTES": CT_WINDOW_MINUTES,
            },
            "threshold_labels": "HEURISTIC / UNVALIDATED GUESS — NET_POSITION_THRESHOLD interprets SEBI 'not substantial' loosely",
            **vstatus("circular_trading"),
        },
        {
            "id": "coordinated_pump",
            "file": "app/detection/coordinated_pump.py",
            "description": "Dormant-account coordinated buying + volume spike",
            "data_availability": "NOT_ACTIVE",
            "data_note": (
                "Requires order/account-level data — not available via broker API. "
                "Needs account identity for every trade in the market. "
                "This detector is INACTIVE and must NOT be counted as running."
            ),
            "thresholds": {
                "MIN_COORDINATING_ACCOUNTS": MIN_COORDINATING_ACCOUNTS,
                "VOLUME_SPIKE_MULTIPLE": VOLUME_SPIKE_MULTIPLE,
            },
            "threshold_labels": "HEURISTIC",
            **vstatus("coordinated_pump"),
        },
        # ── Detectors connected to Fyers API (Phase 3) ──────────────────────────
        {
            "id": "oi_manipulation",
            "file": "app/detection/oi_manipulation.py",
            "adapter": "app/detection/fyers_adapters.py",
            "description": "Open interest concentration + IV decoupling",
            "data_availability": "ACTIVE",
            "data_note": (
                "Connected to Fyers get_option_chain(). "
                "OI-IV decoupling requires TWO consecutive chain snapshots (stored in "
                "option_chain_snapshots table). Fyers provides only current OI — no "
                "historical OI endpoint. First scan cannot run OI-IV decoupling."
            ),
            "thresholds": {
                "OI_CONCENTRATION_THRESHOLD": OI_CONCENTRATION_THRESHOLD,
                "OI_VELOCITY_THRESHOLD": OI_VELOCITY_THRESHOLD,
                "OI_IV_DECOUPLING_THRESHOLD": OI_IV_DECOUPLING_THRESHOLD,
            },
            "threshold_labels": "UNVALIDATED GUESS — no real OI distribution to calibrate against",
            **vstatus("oi_manipulation"),
        },
        {
            "id": "basis_distortion",
            "file": "app/detection/basis_distortion.py",
            "adapter": "app/detection/fyers_adapters.py",
            "description": "Futures/spot spread vs fair-value excess contango/backwardation",
            "data_availability": "ACTIVE",
            "data_note": (
                "Connected to Fyers quotes for the near-month futures contract. "
                "Futures symbol resolved from the nearest expiry in the option chain — "
                "NOT a hardcoded expiry string. Skipped if futures symbol cannot be resolved."
            ),
            "thresholds": {
                "BASIS_DEVIATION_THRESHOLD": BASIS_DEVIATION_THRESHOLD,
            },
            "threshold_labels": "UNVALIDATED GUESS",
            **vstatus("basis_distortion"),
        },
        {
            "id": "option_pinning",
            "file": "app/detection/option_pinning.py",
            "adapter": "app/detection/fyers_adapters.py",
            "description": "Strike OI dominance on near-expiry (max pain manipulation)",
            "data_availability": "ACTIVE_CONDITIONAL",
            "data_note": (
                "Connected to Fyers option chain. Only runs within PIN_EXPIRY_DAYS_THRESHOLD "
                "(default 2 calendar days) of expiry. Outside this window, detection is skipped "
                "automatically — proximity to a high-OI strike outside expiry window is normal."
            ),
            "thresholds": {
                "PIN_DISTANCE_THRESHOLD": PIN_DISTANCE_THRESHOLD,
                "PIN_EXPIRY_DAYS_THRESHOLD": PIN_EXPIRY_DAYS_THRESHOLD,
                "PIN_OI_DOMINANCE_THRESHOLD": PIN_OI_DOMINANCE_THRESHOLD,
            },
            "threshold_labels": "UNVALIDATED GUESS",
            **vstatus("option_pinning"),
        },
        # ── End-of-day detectors on public NSE files (daily cycle) ─────────────
        *[{
            "id": det_id, "file": f"app/detection/{fname}.py", "description": desc, "data_availability": "EOD",
            "data_note": ("Runs in the daily cycle on public NSE end-of-day files (CM bhavcopy, delivery, "
                          "bulk/block deals, announcements). No broker connection needed."),
            "thresholds": {n: _reg_get(n) for n in names},
            "threshold_labels": "UNVALIDATED_HEURISTIC (threshold registry)",
            **vstatus(det_id),
        } for det_id, fname, desc, names in (
            ("volume_delivery_divergence", "volume_delivery_divergence",
             "Volume far above usual while delivery % is far below (vs peers)", ("vdd_volume_z", "vdd_delivery_z")),
            ("bulk_deal_roundtrip", "bulk_deal_roundtrip",
             "Same client buys and sells a scrip via bulk/block deals within days",
             ("bulk_roundtrip_days", "bulk_roundtrip_min_match")),
            ("pump_lifecycle", "pump_lifecycle",
             "Illiquid-scrip pump state machine: accumulation → markup → distribution → collapse",
             ("pump_accum_volume_z", "pump_markup_return_z_sum", "pump_illiquid_turnover_cr")),
            ("circuit_streak", "circuit_streaks", "Repeated upper circuits in an illiquid scrip while peers don't",
             ("circuit_streak_window", "circuit_streak_min_hits", "circuit_peer_max_rate")),
            ("pre_announcement", "pre_announcement",
             "Abnormal return / volume before price-sensitive announcements",
             ("preann_window_days", "preann_t_stat", "preann_volume_z")),
        )],
    ]

    validated_count   = sum(1 for d in detectors if d.get("validated_against_real_manipulation"))
    neg_control_count = sum(1 for d in detectors if d.get("negative_control_tested"))
    live_count        = sum(1 for d in detectors if d.get("data_availability") in ("ACTIVE", "ACTIVE_CONDITIONAL"))
    eod_count         = sum(1 for d in detectors if d.get("data_availability") == "EOD")
    active_count      = live_count + eod_count
    inactive_count    = sum(1 for d in detectors if d.get("data_availability") == "NOT_ACTIVE")

    return {
        "total_detectors": len(detectors),
        "active_detectors": active_count,
        "live_detectors": live_count,
        "eod_detectors": eod_count,
        "inactive_detectors": inactive_count,
        "inactive_reason": (
            f"{inactive_count} detector(s) marked NOT_ACTIVE because they require "
            "order/account-level data for ALL market participants — not available "
            "via broker APIs (Fyers, Kite, Breeze). These are NEVER run and must "
            "NOT be shown as 'active' in any UI."
        ),
        "validated_against_real_manipulation": validated_count,
        "negative_control_tested": neg_control_count,
        "honest_summary": (
            f"{active_count} of {len(detectors)} detectors run on real data: {live_count} live (Fyers), "
            f"{eod_count} end of day (public NSE files). "
            f"{inactive_count} INACTIVE, synthetic only (require order/account-level data unavailable via broker API). "
            f"{validated_count} validated against confirmed manipulation cases. "
            "All thresholds are UNVALIDATED_HEURISTIC."
        ),
        "detectors": detectors,
        "threshold_registry": _registry_api_view(),
        "data_note": (
            "All detection thresholds are UNVALIDATED_HEURISTIC. No SEBI order number, "
            "date, or URL has been verified as the source for any numeric threshold. "
            "These are starting points for screening — not findings of manipulation."
        ),
    }


# ── /api/system/engineering-health ────────────────────────────────────────────

STATUS_MD = pathlib.Path(__file__).resolve().parents[2] / "docs" / "STATUS.md"


def engineering_health(status_md: Optional[pathlib.Path] = None) -> dict:
    """
    The latest recorded test run: the generated header of docs/STATUS.md (written by tools/regen_status.py from
    a real pytest run). Returns {"status": "no_test_run_recorded"} when there is none. NEVER fabricates numbers.
    """
    import re
    path = status_md or STATUS_MD
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    gen = re.search(r"\*\*Generated:\*\*\s*(.+?)\s*$", text, re.M)
    res = re.search(r"\*\*Result \(last run\):\*\*\s*`([^`]+)`", text)
    cmd = re.search(r"\*\*Suite command:\*\*\s*`([^`]+)`", text)
    if not (gen and res):
        return {"status": "no_test_run_recorded",
                "message": "No test run is recorded in docs/STATUS.md (run the suite, then tools/regen_status.py)."}
    line = res.group(1)
    num = lambda k: int(m.group(1)) if (m := re.search(rf"(\d+) {k}", line)) else 0
    dur = re.search(r"in ([\d.]+)s", line)
    return {"status": "recorded", "source": "docs/STATUS.md", "recorded_at": gen.group(1),
            "runs": {"pytest": {"passed": num("passed"), "failed": num("failed"), "skipped": num("skipped"),
                                "duration_s": float(dur.group(1)) if dur else None,
                                "command": cmd.group(1) if cmd else None, "returncode": None, "raw_tail": line}}}


# ── /api/system/mode ──────────────────────────────────────────────────────────

def mode() -> dict:
    """
    Returns current operational mode: 'live' or 'demo'.
    Set SENTINEL_MODE=demo to enable demo mode (seeds show synthetic data).
    Default is 'live' (empty DB, only real Fyers scan data).
    Never hardcoded in HTML — always read from this endpoint.
    """
    import os
    mode = os.environ.get("SENTINEL_MODE", "live").lower()
    if mode not in ("live", "demo"):
        mode = "live"
    return {
        "mode": mode,
        "description": (
            "live: DB contains only real Fyers scan data. "
            "demo: DB may contain synthetic_demo rows from seed scripts."
        ),
        "synthetic_demo_visible": mode == "demo",
        "note": (
            "API endpoints exclude synthetic_demo rows by default. "
            "Pass ?source=synthetic_demo or enable demo mode to include them."
        ),
    }


# ── Database statistics ───────────────────────────────────────────────────────

_STAT_TABLES = (
    "instruments", "orders", "trades", "alerts", "scan_runs",
    "option_chain_snapshots", "evidence_access_log", "scheduler_lock",
)


def db_stats(db) -> dict:
    """Row counts per table, database file/size and SQLite journal mode (real values)."""
    import os
    from sqlalchemy import inspect, text

    bind = db.get_bind()
    existing = set(inspect(bind).get_table_names())
    counts = {
        t: (db.execute(text(f'SELECT COUNT(*) FROM "{t}"')).scalar() if t in existing else None)
        for t in _STAT_TABLES
    }
    path = bind.url.database
    size = os.path.getsize(path) if path and path != ":memory:" and os.path.exists(path) else None
    journal = db.execute(text("PRAGMA journal_mode")).scalar() if bind.dialect.name == "sqlite" else None
    return {
        "dialect": bind.dialect.name,
        "database": path or str(bind.url),
        "size_bytes": size,
        "journal_mode": journal,
        "row_counts": counts,
    }
