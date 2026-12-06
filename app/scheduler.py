"""
app/scheduler.py
=================
Background detection scheduler for Sentinel.

Schedule:
  Market hours (Mon–Fri, 09:15–15:30 IST): scan every SCAN_INTERVAL_MINUTES (default 5).
  After 15:30 IST: one EOD scan (once per day).
  Outside hours / weekends: idle, writes a "skipped: outside market hours" ScanRun.

Exchange holidays:
  We do not maintain a holiday list. If the market is a holiday, Fyers returns
  no live data (volume=0, ltp unchanged from prior session). The scheduler still
  runs and writes a ScanRun; detection_worker will find only closed historical bars
  and report them normally (no live data to pollute results).
  The ScanRun.error_summary will note "holidays not handled; market data may be stale".

Token expiry:
  Fyers tokens expire at ~09:00 IST the next day. If the adapter fails to init,
  the scan is logged as "skipped: not authenticated" — never fake data.

Threading:
  BackgroundScheduler (thread-based) so the same scheduler works inside
  uvicorn and inside the desktop app. Every job opens and closes its own DB
  session in its own thread.

One scanner across processes:
  If the API server and the desktop app share a database, only the holder
  of the "scan" lease (scheduler_lock table: owner + heartbeat) runs
  scheduled scans. The lease expires after 2 x the scan interval, so a
  crashed holder is replaced automatically. Within one process, scans also
  share scan_service's lock, so a manual "Scan now" and a scheduled scan
  never overlap.

Config env vars:
  SCAN_INTERVAL_MINUTES  — how often to scan during market hours (default 5)
  LOOKBACK_SESSIONS      — passed through to detection_worker (default 5)
"""

import logging
import os
import socket
import threading
import uuid
from datetime import datetime, timedelta, date
from typing import Optional

import pytz
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import delete, or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import SessionLocal
from app.db.models import ScanRun, SchedulerLock

logger = logging.getLogger(__name__)

IST = pytz.timezone("Asia/Kolkata")

SCAN_INTERVAL_MINUTES: int = int(os.environ.get("SCAN_INTERVAL_MINUTES", "5"))

# Track whether we've run the EOD scan for the current date
_eod_done_for: date = None


def _now_ist() -> datetime:
    return datetime.now(IST)


def _is_market_open(now_ist: datetime) -> bool:
    """True during Mon–Fri 09:15–15:30 IST."""
    if now_ist.weekday() >= 5:   # Saturday=5, Sunday=6
        return False
    market_open  = now_ist.replace(hour=9,  minute=15, second=0, microsecond=0)
    market_close = now_ist.replace(hour=15, minute=30, second=0, microsecond=0)
    return market_open <= now_ist <= market_close


def _is_eod(now_ist: datetime) -> bool:
    """True in the 30-minute window after market close (15:30–16:00) on weekdays."""
    if now_ist.weekday() >= 5:
        return False
    eod_start = now_ist.replace(hour=15, minute=30, second=0, microsecond=0)
    eod_end   = now_ist.replace(hour=16, minute=0,  second=0, microsecond=0)
    return eod_start <= now_ist < eod_end


def _write_skipped_run(db: Session, reason: str, mode: str) -> None:
    """Write a ScanRun row for a scan that was skipped (no data fetched)."""
    now = datetime.utcnow()
    run = ScanRun(
        id=str(uuid.uuid4()),
        started_at=now,
        finished_at=now,
        mode=mode,
        status="skipped",
        symbols_scanned=0,
        symbols_failed=0,
        detections=0,
        alerts_created=0,
        alerts_updated=0,
        error_summary=reason,
    )
    db.add(run)
    try:
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error("Could not write skipped ScanRun: %s", e)


# ---------------------------------------------------------------------------
# Cross-process lease
# ---------------------------------------------------------------------------

LEASE_NAME = "scan"
# Identifies this process in scheduler_lock.owner.
OWNER = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
OTHER_PROCESS_MESSAGE = "Scheduler running in another process"

_interval_minutes: int = SCAN_INTERVAL_MINUTES


def _lease_ttl() -> timedelta:
    return timedelta(minutes=2 * _interval_minutes)


def acquire_lease(db: Session, owner: str = OWNER, now: Optional[datetime] = None) -> bool:
    """
    Take or renew the scan lease. True if `owner` holds it afterwards.
    Atomic: the UPDATE only matches our own row or an expired one, and the
    INSERT for a missing row is guarded by the primary key.
    """
    now = now or datetime.utcnow()
    cutoff = now - _lease_ttl()
    res = db.execute(
        update(SchedulerLock)
        .where(SchedulerLock.name == LEASE_NAME)
        .where(or_(SchedulerLock.owner == owner, SchedulerLock.heartbeat_at < cutoff))
        .values(owner=owner, heartbeat_at=now)
    )
    if res.rowcount == 1:
        db.commit()
        return True
    db.rollback()
    if db.get(SchedulerLock, LEASE_NAME) is not None:
        return False  # held by another live process
    try:
        db.add(SchedulerLock(name=LEASE_NAME, owner=owner, heartbeat_at=now))
        db.commit()
        return True
    except IntegrityError:
        db.rollback()  # another process inserted it first
        return False


def release_lease(db: Session, owner: str = OWNER) -> None:
    db.execute(delete(SchedulerLock).where(SchedulerLock.name == LEASE_NAME, SchedulerLock.owner == owner))
    db.commit()


def lease_info(db: Session, now: Optional[datetime] = None) -> dict:
    """Current lease holder, whether it is still fresh, and whether it is us."""
    now = now or datetime.utcnow()
    row = db.get(SchedulerLock, LEASE_NAME)
    if row is None:
        return {"owner": None, "fresh": False, "ours": False, "heartbeat_at": None}
    fresh = row.heartbeat_at >= now - _lease_ttl()
    return {
        "owner": row.owner,
        "fresh": fresh,
        "ours": row.owner == OWNER,
        "heartbeat_at": row.heartbeat_at.isoformat() + "Z",
    }


# ---------------------------------------------------------------------------
# The scheduled job
# ---------------------------------------------------------------------------

def scheduled_scan() -> None:
    """
    Called by APScheduler every interval (in a scheduler thread).
    Only the lease holder scans; others return immediately.
    Decides whether to run intraday scan, EOD scan, or skip.
    """
    global _eod_done_for

    db: Session = SessionLocal()
    try:
        if not acquire_lease(db):
            logger.debug("[scheduler] %s — skipping this tick.", OTHER_PROCESS_MESSAGE)
            return
    except Exception as e:
        logger.error("[scheduler] Lease check failed: %s", e, exc_info=True)
        return
    finally:
        db.close()

    now = _now_ist()
    today = now.date()

    try:
        if _is_market_open(now):
            logger.info("[scheduler] Market open — running intraday scan at %s IST", now.strftime("%H:%M"))
            _do_scan(mode="intraday")

        elif _is_eod(now) and _eod_done_for != today:
            # EOD scan — only once per day
            logger.info("[scheduler] EOD window — running end-of-day scan at %s IST", now.strftime("%H:%M"))
            _do_scan(mode="eod")
            _eod_done_for = today

        else:
            reason = (
                "outside market hours (09:15–15:30 IST Mon–Fri)"
                if now.weekday() < 5
                else "weekend"
            )
            if _eod_done_for == today:
                reason = "EOD scan already completed for today"
            logger.debug("[scheduler] Skipping scan: %s", reason)
            # Write a skipped row only once per 30 minutes to avoid flooding the table
            db = SessionLocal()
            try:
                last_run = db.query(ScanRun).order_by(ScanRun.started_at.desc()).first()
                cutoff = datetime.utcnow() - timedelta(minutes=30)
                if last_run is None or last_run.started_at < cutoff:
                    _write_skipped_run(db, reason, mode="intraday")
            finally:
                db.close()

    except Exception as e:
        logger.error("[scheduler] Unhandled error in scheduled_scan: %s", e, exc_info=True)


def _do_scan(mode: str) -> None:
    """Run one scan with a DB session opened (and closed) in this thread."""
    db: Session = SessionLocal()
    try:
        _do_scan_blocking(db, mode)
    finally:
        db.close()


def _do_scan_blocking(db: Session, mode: str) -> None:
    """
    Perform an actual detection scan.  Checks token validity first.
    Records a "skipped: not authenticated" ScanRun if token is missing/stale.
    """
    from app.services import scan_service

    # Token check — never fake data if token is absent
    try:
        from data.ingest.fyers_stream import FyersMarketDataAdapter
        adapter = FyersMarketDataAdapter()
        status  = adapter.get_connection_status()
        from data.ingest import upstox
        from data.ingest.market_data import preferred
        if upstox.token() and preferred() == "upstox":
            logger.info("[scheduler] Upstox chosen in Settings; Fyers is the fallback")
        elif not status.get("token_valid", False) and upstox.token():
            logger.warning("[scheduler] Fyers token missing or expired; the scan falls back to Upstox")
        elif not status.get("token_valid", False):
            reason = "not authenticated — Fyers token missing or expired. Re-run get_token.py."
            logger.warning("[scheduler] %s", reason)
            _write_skipped_run(db, reason, mode=mode)
            return
        # Holidays: we cannot know for certain but log it
        logger.info(
            "[scheduler] Token valid (prefix: %s). Note: exchange holidays are not handled — "
            "if today is a holiday, market data will be stale (last session).",
            status.get("app_id_prefix", "?"),
        )
    except Exception as e:
        reason = f"Fyers adapter init error: {e}"
        logger.error("[scheduler] %s", reason)
        _write_skipped_run(db, reason, mode=mode)
        return

    # Run detection through scan_service so it shares the in-process scan lock
    try:
        source = "eod_history" if mode == "eod" else "live_fyers"
        result = scan_service.run_watchlist_scan(db, scan_service.scan_list(db), mode=mode, source=source)
        if result.get("status") == "already_running":
            logger.info("[scheduler] A scan is already running in this process — skipped.")
            return
        logger.info(
            "[scheduler] %s scan complete: %d scanned, %d detections, "
            "%d alerts_created, %d alerts_updated, %d failed",
            mode,
            result.get("symbols_scanned", 0),
            len(result.get("detections", [])),
            result.get("alerts_created", 0),
            result.get("alerts_updated", 0),
            result.get("symbols_failed", 0),
        )
    except Exception as e:
        logger.error("[scheduler] Scan error during %s scan: %s", mode, e, exc_info=True)


# ---------------------------------------------------------------------------
# Scheduler lifecycle
# ---------------------------------------------------------------------------

_scheduler: Optional[BackgroundScheduler] = None
_lifecycle_lock = threading.Lock()


def _daily_cycle_job() -> None:
    """Runs scheduled_daily_cycle (it decides itself whether it's time; once per day). Never raises."""
    try:
        from app.services.daily_service import scheduled_daily_cycle
        scheduled_daily_cycle(now_ist=_now_ist().replace(tzinfo=None))
    except Exception as e:
        logger.error("[scheduler] Daily cycle failed: %s", e)


def start_scheduler(interval_minutes: Optional[int] = None) -> BackgroundScheduler:
    """
    Start the background scheduler (thread-based; safe in uvicorn and in the
    desktop app). Scans only run while this process holds the scan lease.
    """
    global _scheduler, _interval_minutes
    with _lifecycle_lock:
        if _scheduler is not None and _scheduler.running:
            logger.warning("Scheduler already running — not starting again.")
            return _scheduler

        _interval_minutes = int(interval_minutes or SCAN_INTERVAL_MINUTES)
        _scheduler = BackgroundScheduler(timezone=str(IST))
        _scheduler.add_job(
            scheduled_scan,
            IntervalTrigger(minutes=_interval_minutes, timezone=str(IST)),
            id="sentinel_scan",
            name="Sentinel scheduled scan",
            max_instances=1,          # never run two scans concurrently
            coalesce=True,
            misfire_grace_time=60,    # if a scan fires late, skip it rather than pile up
        )
        # Daily self-adaptation loop (architecture Part 3): evenings, polls until NSE's EOD files exist.
        _scheduler.add_job(
            _daily_cycle_job,
            IntervalTrigger(minutes=15, timezone=str(IST)),
            id="nirikshak_daily_cycle",
            name="Nirikshak daily cycle",
            max_instances=1,
            coalesce=True,
            misfire_grace_time=300,
        )
        _scheduler.start()

    # Claim the lease straight away so status is accurate before the first tick.
    db = SessionLocal()
    try:
        acquire_lease(db)
    except Exception as e:
        logger.error("[scheduler] Initial lease check failed: %s", e)
    finally:
        db.close()

    logger.info(
        "[scheduler] Started. Interval: every %d min. Market hours: 09:15–15:30 IST Mon–Fri.",
        _interval_minutes,
    )
    return _scheduler


def stop_scheduler() -> None:
    """Stop the scheduler and release the scan lease if this process holds it."""
    global _scheduler
    with _lifecycle_lock:
        if _scheduler and _scheduler.running:
            _scheduler.shutdown(wait=False)
            logger.info("[scheduler] Stopped.")
        _scheduler = None
    db = SessionLocal()
    try:
        release_lease(db)
    except Exception as e:
        logger.error("[scheduler] Lease release failed: %s", e)
    finally:
        db.close()


def scheduler_status() -> dict:
    """
    State for the status bar / API:
      stopped — not running in this process
      active  — running here and holding the scan lease
      standby — running here, but another process holds the lease
    `other_process` is True whenever another live process holds the lease.
    """
    running = bool(_scheduler is not None and _scheduler.running)
    try:
        db = SessionLocal()
        try:
            info = lease_info(db)
        finally:
            db.close()
    except Exception as e:
        info = {"owner": None, "fresh": False, "ours": False, "heartbeat_at": None, "error": str(e)}

    other_process = bool(info["fresh"] and not info["ours"])
    if not running:
        state = "stopped"
    elif info["fresh"] and info["ours"]:
        state = "active"
    else:
        state = "standby"

    next_run = None
    if running:
        job = _scheduler.get_job("sentinel_scan")
        if job and job.next_run_time:
            next_run = job.next_run_time.isoformat()

    if other_process:
        message = OTHER_PROCESS_MESSAGE
    elif state == "active":
        message = f"Scheduler running (every {_interval_minutes} min)"
    elif state == "standby":
        message = "Scheduler waiting for the scan lease"
    else:
        message = "Scheduler stopped"

    return {
        "running": running,
        "state": state,
        "other_process": other_process,
        "message": message,
        "interval_minutes": _interval_minutes,
        "next_run": next_run,
        "lease_owner": info["owner"],
        "lease_heartbeat_at": info["heartbeat_at"],
    }
