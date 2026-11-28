"""
app/main.py
===========
FastAPI application entry point.

Routers:
  Legacy (no prefix, backward compat):
    /health, /detect/spoofing, /alerts, /alerts/{id}/evidence-log

  New API routers (all under /api/):
    /api/instruments
    /api/alerts         (extended: filters, PATCH status, SEBI escalation)
    /api/audit
    /api/system
    /api/backtest
    /api/live           (Fyers live market data — quotes, depth, option chain)
    /api/live/scan*     (detection endpoints, scan_runs, heatmap)

Static:
    /dashboard/*  → dashboard/static/

Scheduler:
    Background APScheduler fires every SCAN_INTERVAL_MINUTES (default 5).
    During market hours (09:15–15:30 IST Mon–Fri): runs intraday detection.
    After close: one EOD scan per day.
    If token is missing/expired: writes "skipped: not authenticated" ScanRun row.
"""
import os
import pathlib
from contextlib import asynccontextmanager

# Load .env file if present (before any other imports that read env vars)
try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=pathlib.Path(__file__).parent.parent / ".env", override=False)
except ImportError:
    pass  # python-dotenv not installed; env vars must be set externally

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.db.session import init_db
from app.services.errors import ServiceError
from app.api.routes import router as legacy_router
from app.api.instruments import router as instruments_router
from app.api.alerts_ext import router as alerts_ext_router
from app.api.audit import router as audit_router
from app.api.system import router as system_router
from app.api.backtest_api import router as backtest_router
from app.api.live_market import router as live_router
from app.api.live_detect import router as live_detect_router
from app.api.reports import router as reports_router

logger = logging.getLogger(__name__)


def scheduler_autostart_enabled() -> bool:
    """SENTINEL_SCHEDULER_AUTOSTART: default true; 0/false/no/off disables it."""
    value = os.environ.get("SENTINEL_SCHEDULER_AUTOSTART", "true").strip().lower()
    return value not in ("0", "false", "no", "off")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    FastAPI lifespan context manager.
    Runs init_db and starts the scheduler on startup; stops scheduler on shutdown.
    """
    # Startup
    init_db()
    logger.info("DB initialised.")

    # init_db() also backfills alert event_date (IST) and merges any
    # resulting duplicates — see app/db/session.py.

    # Start background scanner unless SENTINEL_SCHEDULER_AUTOSTART is off
    # (default on for the server, as before; the desktop app defaults to off).
    if scheduler_autostart_enabled():
        try:
            from app.scheduler import start_scheduler
            start_scheduler()
            logger.info("Detection scheduler started.")
        except Exception as e:
            logger.error("Could not start scheduler: %s", e)
    else:
        logger.info("Scheduler not started (SENTINEL_SCHEDULER_AUTOSTART is off).")

    yield

    # Shutdown
    try:
        from app.scheduler import stop_scheduler
        stop_scheduler()
    except Exception:
        pass


app = FastAPI(
    title="NIRIKSHAK — AIML-Powered Financial Market Surveillance and Manipulation Detection System",
    description=(
        "Order-level surveillance for Indian markets (equities, penny stocks, "
        "indices, futures, options) with evidence-first alerting for SEBI/exchange "
        "verification. Operational dashboard at /dashboard/."
    ),
    version="0.3.0",
    lifespan=lifespan,
)


@app.exception_handler(ServiceError)
def _service_error_handler(request: Request, exc: ServiceError):
    # Services raise transport-neutral errors; this is their only HTTP mapping.
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

# Only same-machine browser origins (http://127.0.0.1 / http://localhost, any
# port). No cookies are used — auth is the X-API-Key header
# (app/security/api_auth.py) — so credentials stay off.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"^http://(127\.0\.0\.1|localhost)(:\d+)?$",
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["Content-Type", "X-API-Key"],
)


# ── Routers ────────────────────────────────────────────────────────────────────

# Legacy endpoints — no prefix, backward compatible
app.include_router(legacy_router)

# New API endpoints
app.include_router(instruments_router)
app.include_router(alerts_ext_router)
app.include_router(audit_router)
app.include_router(system_router)
app.include_router(backtest_router)
app.include_router(live_router)          # Fyers live market data
app.include_router(live_detect_router)   # Real-time detection scan + scan_runs
app.include_router(reports_router)       # Phase 5: EOD watch reports


# ── Dashboard static files ─────────────────────────────────────────────────────
_DASHBOARD_STATIC = pathlib.Path(__file__).parent.parent / "dashboard" / "static"
if _DASHBOARD_STATIC.exists():
    app.mount(
        "/dashboard",
        StaticFiles(directory=str(_DASHBOARD_STATIC), html=True),
        name="dashboard",
    )

# ── Operational Console ────────────────────────────────────────────────────────
# Serves the consolidated regulatory surveillance console at /console/.
_CONSOLE_DIR = pathlib.Path(__file__).parent.parent / "console"
if _CONSOLE_DIR.exists():
    app.mount(
        "/console",
        StaticFiles(directory=str(_CONSOLE_DIR), html=True),
        name="console",
    )
