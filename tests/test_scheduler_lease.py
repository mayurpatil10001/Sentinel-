"""
tests/test_scheduler_lease.py
=============================
One scanner at a time:
  - across processes: the scheduler_lock lease (owner + heartbeat, TTL 2x interval)
  - within a process: scan_service's scan lock, shared by API, desktop and scheduler
"""
import threading
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
import pytz
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.scheduler as sched
from app.db.models import Base, SchedulerLock

IST = pytz.timezone("Asia/Kolkata")


@pytest.fixture
def Session(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine)
    monkeypatch.setattr(sched, "SessionLocal", factory)
    monkeypatch.setattr(sched, "_interval_minutes", 5)  # TTL = 10 min
    return factory


T = datetime(2026, 11, 24, 5, 0, 0)


def test_only_one_owner_holds_the_lease(Session):
    db = Session()
    assert sched.acquire_lease(db, owner="A", now=T)
    assert not sched.acquire_lease(db, owner="B", now=T + timedelta(minutes=1))
    assert sched.acquire_lease(db, owner="A", now=T + timedelta(minutes=5))   # renew
    assert db.get(SchedulerLock, "scan").owner == "A"


def test_lease_expires_after_two_intervals(Session):
    db = Session()
    assert sched.acquire_lease(db, owner="A", now=T)
    assert not sched.acquire_lease(db, owner="B", now=T + timedelta(minutes=9))
    assert sched.acquire_lease(db, owner="B", now=T + timedelta(minutes=11))  # A went silent
    assert not sched.acquire_lease(db, owner="A", now=T + timedelta(minutes=12))


def test_release_only_drops_own_lease(Session):
    db = Session()
    sched.acquire_lease(db, owner="A", now=T)
    sched.release_lease(db, owner="B")
    assert db.get(SchedulerLock, "scan").owner == "A"
    sched.release_lease(db, owner="A")
    assert db.get(SchedulerLock, "scan") is None


def test_non_holder_does_not_scan(Session):
    db = Session()
    db.add(SchedulerLock(name="scan", owner="other-process", heartbeat_at=datetime.utcnow()))
    db.commit()

    market_open = IST.localize(datetime(2026, 11, 23, 11, 0))  # Monday
    with patch.object(sched, "_now_ist", return_value=market_open), \
         patch.object(sched, "_do_scan") as do_scan:
        sched.scheduled_scan()
    do_scan.assert_not_called()


def test_holder_scans(Session):
    market_open = IST.localize(datetime(2026, 11, 23, 11, 0))
    with patch.object(sched, "_now_ist", return_value=market_open), \
         patch.object(sched, "_do_scan") as do_scan:
        sched.scheduled_scan()
    do_scan.assert_called_once_with(mode="intraday")


def test_status_reports_other_process(Session):
    db = Session()
    db.add(SchedulerLock(name="scan", owner="other-process", heartbeat_at=datetime.utcnow()))
    db.commit()
    status = sched.scheduler_status()
    assert status["state"] == "stopped"
    assert status["other_process"] is True
    assert status["message"] == "Scheduler running in another process"


def test_start_stop_real_background_scheduler(Session):
    try:
        sched.start_scheduler(interval_minutes=5)
        status = sched.scheduler_status()
        assert status["running"] is True
        assert status["state"] == "active"
        assert status["lease_owner"] == sched.OWNER
    finally:
        sched.stop_scheduler()
    status = sched.scheduler_status()
    assert status["running"] is False
    assert status["state"] == "stopped"
    assert status["lease_owner"] is None  # released on stop


def _fake_scan_result():
    return {"scan_id": "x", "symbols_scanned": 0, "alerts_created": 0,
            "alerts_updated": 0, "detections": []}


def test_one_watchlist_scan_at_a_time_in_process(Session):
    from app.services import scan_service

    started, release = threading.Event(), threading.Event()

    def slow_scan(db, symbols, mode="manual", source="live_fyers"):
        started.set()
        release.wait(5)
        return {"scan_id": "x", "symbols_scanned": 0, "alerts_created": 0,
                "alerts_updated": 0, "detections": []}

    results = {}
    with patch.object(scan_service, "_run_scan", slow_scan):
        t = threading.Thread(target=lambda: results.setdefault("first", scan_service.run_watchlist_scan(Session())))
        t.start()
        assert started.wait(5)
        assert scan_service.is_scan_running()
        results["second"] = scan_service.run_watchlist_scan(Session())
        release.set()
        t.join(5)

    assert results["second"]["status"] == "already_running"
    assert results["first"]["status"] == "complete"
    assert not scan_service.is_scan_running()


# ── manual "Scan now" uses the same lease, short-lived ────────────────────────

def test_manual_scan_refused_when_another_process_holds_lease(Session):
    from app.services import scan_service

    db = Session()
    db.add(SchedulerLock(name="scan", owner="desktop-pc:4242:abcd", heartbeat_at=datetime.utcnow()))
    db.commit()
    with patch.object(scan_service, "_run_scan") as run:
        out = scan_service.run_watchlist_scan(Session())
    run.assert_not_called()
    assert out["status"] == "already_running"
    assert out["message"] == "Scan already running in desktop-pc:4242:abcd"
    assert not scan_service.is_scan_running()
    assert scan_service._scan_lock.acquire(blocking=False)  # refusal must not leak the lock
    scan_service._scan_lock.release()


def test_manual_scan_takes_and_releases_short_lived_lease(Session):
    from app.services import scan_service

    seen = {}

    def scan(db, symbols, mode="manual", source="live_fyers"):
        seen["owner_during_scan"] = sched.lease_info(db)["owner"]
        return _fake_scan_result()

    with patch.object(scan_service, "_run_scan", scan):
        out = scan_service.run_watchlist_scan(Session())
    assert out["status"] == "complete"
    assert seen["owner_during_scan"] == sched.OWNER
    assert Session().get(SchedulerLock, "scan") is None  # released when done


def test_scheduled_scan_keeps_its_lease(Session):
    from app.services import scan_service

    db = Session()
    assert sched.acquire_lease(db)  # this process's scheduler holds it
    with patch.object(scan_service, "_run_scan", lambda *a, **k: _fake_scan_result()):
        scan_service.run_watchlist_scan(Session(), mode="intraday")
    assert Session().get(SchedulerLock, "scan").owner == sched.OWNER
