"""
Runs the daily self-adaptation loop on the real platform: wires the loop's
injected steps to ingest (backfill + L0 gate), the MarketStore, the L1/L3
score tables, the public-data detectors and the verdict count.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import yaml

from app.ingest.disclosures import ingest_holders
from app.ingest.quality import day_quality, learnable_days
from app.ingest.state import IngestState
from app.nirikshak_ai.daily_loop import BRIEFING, EVENTS, KB, LAB, DailyLoop, Steps
from app.nirikshak_ai.normality import FEATURES
from app.services import anomaly_service, intelligence_service, normality_service
from app.services.case_signals import case_signals

logger = logging.getLogger(__name__)
_CONFIG = Path(__file__).resolve().parents[2] / "config" / "daily_loop.yaml"
_run_lock = threading.Lock()
HOLDER_FILINGS_PER_DAY = 40          # polite: about 11 MB a day
PRE_FIX = "promoted (pre-fix, not evaluable)"
COLD_START = "promoted (cold start)"


def config() -> dict:
    return yaml.safe_load(_CONFIG.read_text(encoding="utf-8")) or {}


def _store_near_misses(near: list) -> None:
    from app.services.public_detection_service import _store_near_misses as store
    store(near)


def _fusion_weights() -> dict:
    """The AI engine's current L5 fusion weights (fixed formula until learned from verdicts)."""
    from app.db.session import SessionLocal
    from app.services import ai_service
    db = SessionLocal()
    try:
        return dict(ai_service.get_engine(db).fusion.weights)
    finally:
        db.close()


def _verdict_count() -> int:
    """Recorded verdicts (analyst / SEBI). 0 if the alerts DB isn't reachable."""
    try:
        from app.db.models import Verdict
        from app.db.session import SessionLocal
        db = SessionLocal()
        try:
            return db.query(Verdict).count()
        finally:
            db.close()
    except Exception:
        return 0


def _sebi_orders() -> None:
    """New SEBI orders wait for a person's review; a refusal or an error never blocks the cycle."""
    from app.db.session import SessionLocal
    from app.services import sebi_order_service
    db = SessionLocal()
    try:
        logger.info("SEBI orders: %s", sebi_order_service.refresh(db))
    except Exception as e:
        db.rollback()
        logger.warning("SEBI orders not read: %s", e)
    finally:
        db.close()


def build_steps(platform, ingest: Optional[Callable[[date], None]] = None, verdicts=_verdict_count) -> Steps:
    ms = platform.market_store

    def do_ingest(day):
        if ingest is None:
            from app.ingest.backfill import run_backfill
            run_backfill(platform, day, day)
            try:
                ingest_holders(platform, day, HOLDER_FILINGS_PER_DAY)
            except Exception as e:                       # only the network uses holders: never blocks the cycle
                logger.warning("Shareholding filings not read for %s: %s", day, e)
            _sebi_orders()
        else:
            ingest(day)
        st = IngestState(platform.data_dir)
        return {"passed": day in learnable_days(st, day, day), "quality": day_quality(st, day),
                "stale_sources": st.stale_sources(day)}

    def write_scores(day, r1, r3):
        ms.write(normality_service.DATASET, day, normality_service.residual_frame(r1, _closes(day, r1.symbols)))
        ms.write(anomaly_service.DATASET, day, anomaly_service.anomaly_frame(r3))

    def _closes(day, symbols):
        cm = ms.read("cm_bhavcopy", day, day, columns=["symbol", "close"]).drop_duplicates("symbol").set_index("symbol")
        return cm["close"].reindex(symbols).to_numpy(float)

    def signals(day):
        from app.services.public_detection_service import run_public_detectors
        return run_public_detectors(platform, day)["signals"]

    def quiet_inputs(days):
        out = []
        for d in days:
            df = ms.read(normality_service.DATASET, date.fromisoformat(d), date.fromisoformat(d))
            if not df.empty:
                from app.nirikshak_ai.anomaly.inputs import prepare
                raw, n_obs = normality_service.l3_inputs(df)
                out.append((prepare(df["symbol"].tolist(), raw, n_obs)[0], df["peer_group"].to_numpy()))
        return out

    def recent_inputs(day, n):
        st = IngestState(platform.data_dir)
        prior = [d for d in learnable_days(st, date(1900, 1, 1), day) if d < day][-n:]
        out = [normality_service.build_day_data(ms, d) for d in prior]
        return [x for x in out if x is not None]

    from app.services.context_service import saved_industries
    from app.services.public_detection_service import out_of_scope
    sectors = saved_industries(platform)                  # peer groups stay within a sector
    return Steps(ingest=do_ingest, day_input=lambda d: normality_service.build_day_data(ms, d, sectors),
                 write_scores=write_scores, signals=signals, quiet_inputs=quiet_inputs, verdict_count=verdicts,
                 recent_inputs=recent_inputs,
                 case_signals=case_signals,
                 fusion_weights=_fusion_weights, near_miss_sink=_store_near_misses,
                 intelligence=lambda day: intelligence_service.run_day(platform, day),
                 out_of_scope=lambda day: out_of_scope(ms, day))


def _loop(platform, steps, **kw) -> DailyLoop:
    return DailyLoop(platform.model_store, platform.clock, steps,
                     config={k: v for k, v in config().items() if k not in ("schedule", "retention")},
                     calendar=normality_service.calendar_config(platform.data_dir), **kw)


WARM_START_DAYS = 250
MIN_WARM_DAYS = 40


def warm_start_status(platform) -> dict:
    """needed = the anomaly models can't score yet and enough backfilled days are stored to teach them."""
    days = learnable_days(IngestState(platform.data_dir), date(1900, 1, 1), platform.clock.today_ist())
    kb = platform.model_store.load(KB)
    return {"days_available": len(days), "has_champion": kb is not None,
            "needed": not (kb or {}).get("history", {}).get("case_counts") and len(days) >= MIN_WARM_DAYS}


def warm_start(platform, days: int = WARM_START_DAYS, on_day=None) -> dict:
    """Teach L1 and L3 from the last `days` backfilled trading days, into the app's own model store. No alerts."""
    from app import scheduler as sched
    from app.db.session import SessionLocal
    use = learnable_days(IngestState(platform.data_dir), date(1900, 1, 1), platform.clock.today_ist())[-days:]
    db = SessionLocal()
    try:
        info = sched.lease_info(db)
        held_before = info["ours"] and info["fresh"]
        if not sched.acquire_lease(db):
            raise RuntimeError(f"Warm start not started: scheduler running in {sched.lease_info(db)['owner']}")
        try:
            with _run_lock:
                return _loop(platform, build_steps(platform)).warm_start(use, on_day)
        finally:
            if not held_before:
                sched.release_lease(db)
    finally:
        db.close()


CLAIM_TTL = timedelta(minutes=5)       # a running claim without a heartbeat this long = crashed
HEARTBEAT_S = 30


def claim_cycle(db, trade_date: date, owner: str, now: Optional[datetime] = None) -> tuple[bool, dict]:
    """
    Claim `trade_date` for this process. (True, row) if we hold it now; (False, row) if another process
    is running it (fresh heartbeat) or finished it. Stale-running and failed claims are taken over.
    Atomic across processes: the INSERT is guarded by the unique trade_date, the takeover UPDATE only
    matches a stale or failed row.
    """
    from sqlalchemy import or_, update
    from sqlalchemy.exc import IntegrityError

    from app.db.models import DailyCycleRun

    now = now or datetime.utcnow()
    try:
        db.add(DailyCycleRun(trade_date=trade_date, owner=owner, status="running", started_at=now,
                             heartbeat_at=now, detail=""))
        db.commit()
        return True, _row(db, trade_date)
    except IntegrityError:
        db.rollback()
    res = db.execute(
        update(DailyCycleRun).where(DailyCycleRun.trade_date == trade_date)
        .where(or_(DailyCycleRun.status == "failed",
                   (DailyCycleRun.status == "running") & (DailyCycleRun.heartbeat_at < now - CLAIM_TTL)))
        .values(owner=owner, status="running", started_at=now, heartbeat_at=now, finished_at=None,
                detail="reclaimed (previous claim failed or went stale)"))
    db.commit()
    return res.rowcount == 1, _row(db, trade_date)


def _row(db, trade_date) -> dict:
    from app.db.models import DailyCycleRun
    db.expire_all()
    r = db.get(DailyCycleRun, trade_date)
    return {"trade_date": r.trade_date.isoformat(), "owner": r.owner, "status": r.status,
            "heartbeat_at": r.heartbeat_at.isoformat(), "detail": r.detail} if r else {}


def _finish(trade_date, owner, status, detail="") -> None:
    from sqlalchemy import update

    from app.db.models import DailyCycleRun
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        db.execute(update(DailyCycleRun).where(DailyCycleRun.trade_date == trade_date, DailyCycleRun.owner == owner)
                   .values(status=status, finished_at=datetime.utcnow(), heartbeat_at=datetime.utcnow(),
                           detail=detail[:1024]))
        db.commit()
    finally:
        db.close()


def _heartbeat(trade_date, owner, stop: threading.Event) -> None:
    from sqlalchemy import update

    from app.db.models import DailyCycleRun
    from app.db.session import SessionLocal
    while not stop.wait(HEARTBEAT_S):
        db = SessionLocal()
        try:
            db.execute(update(DailyCycleRun).where(DailyCycleRun.trade_date == trade_date,
                                                   DailyCycleRun.owner == owner)
                       .values(heartbeat_at=datetime.utcnow()))
            db.commit()
        except Exception as e:
            logger.warning("Daily cycle heartbeat failed: %s", e)
        finally:
            db.close()


def _skipped(day, msg, **extra) -> dict:
    logger.info(msg)
    return {"day": day.isoformat(), "decision": "skipped", "reasons": [msg], "skipped": True, **extra}


def run_daily_cycle(platform, day: Optional[date] = None, ingest=None, challenger_hook=None, verdicts=None) -> dict:
    """
    Once per trading date across processes: claim the date in daily_cycle_runs, take the scheduler_lock
    lease (as a manual scan does), run, then mark the claim done / failed.
    """
    from app import scheduler as sched
    from app.db.session import SessionLocal

    day = day or platform.clock.today_ist()
    owner = sched.OWNER
    db = SessionLocal()
    try:
        ok, row = claim_cycle(db, day, owner)
        if not ok:
            return _skipped(day, f"Daily cycle for {day.isoformat()} already run by {row['owner']}",
                            claim=row)
        info = sched.lease_info(db)
        held_before = info["ours"] and info["fresh"]
        if not sched.acquire_lease(db):
            holder = sched.lease_info(db)["owner"]
            _finish(day, owner, "failed", f"scheduler lease held by {holder}")
            return _skipped(day, f"Daily cycle for {day.isoformat()} not started: scheduler running in {holder}")
    finally:
        db.close()

    stop = threading.Event()
    beat = threading.Thread(target=_heartbeat, args=(day, owner, stop), daemon=True)
    beat.start()
    try:
        loop = _loop(platform, build_steps(platform, ingest, verdicts or _verdict_count),
                     challenger_hook=challenger_hook)
        with _run_lock:
            out = loop.run(day)
        _finish(day, owner, "done", out["decision"])
    except BaseException as e:
        _finish(day, owner, "failed", f"{type(e).__name__}: {e}")
        raise
    finally:
        stop.set()
        if not held_before:
            db = SessionLocal()
            try:
                sched.release_lease(db, owner)
            finally:
                db.close()
    logger.info("Daily cycle %s: %s (%s); timing %s", day, out["decision"], "; ".join(out["reasons"]),
                out.get("timing_s"))
    from app.services import baseline_service, eod_alert_service
    out["baselines"] = baseline_service.after_cycle(platform, day)          # 30-day volume / order size
    out["eod_alerts"] = eod_alert_service.after_cycle(platform, day, out)   # top-K cases → eod_daily alerts
    out["weak_labels"] = _weak_labels(platform, day)
    from app.services import emerging_service
    out["emerging"] = emerging_service.after_cycle(platform, day, out)
    try:
        from app.services import storage_service
        out["pruned"] = storage_service.prune(platform.model_store, config().get("retention"))
    except Exception as e:                                                   # never fails the cycle
        logger.warning("Model-store retention skipped for %s: %s", day, e)
    return out


def _weak_labels(platform, day) -> int:
    from app.db.session import SessionLocal
    """Separate weak-label head: alerts whose horizon passed get ASM/GSM / price-band labels. Never fails the cycle."""
    try:
        from app.services import ai_service
        db = SessionLocal()
        try:
            return ai_service.learn_weak_labels(db, day, platform)
        finally:
            db.close()
    except Exception as e:
        logger.warning("Weak-label learning skipped for %s: %s", day, e)
        return 0


def scheduled_daily_cycle(platform=None, now_ist: Optional[datetime] = None) -> Optional[dict]:
    """
    Scheduler entry (every 15 min, evenings, Mon–Fri). Runs once per day: waits until today's CM bhavcopy
    is available (backfill finds it), then runs; at the give-up time it runs anyway so the day is recorded
    (data_gate_failed) and yesterday's knowledge stays in use.
    """
    from app.platform.profile import get_platform
    platform = platform or get_platform()
    now_ist = now_ist or datetime.combine(platform.clock.today_ist(), dtime(0, 0))
    day = now_ist.date()
    sch = config().get("schedule", {})
    start, give_up = (dtime.fromisoformat(sch.get(k, v)) for k, v in (("start", "18:30"), ("give_up", "23:00")))
    if day.weekday() >= 5 or now_ist.time() < start:
        return None
    from app.ingest.backfill import run_backfill
    if any(b.get("day") == day.isoformat() for b in _recent(platform, BRIEFING, 3)):     # already done today:
        stale = IngestState(platform.data_dir).stale_sources(day)                        # fetch late files again
        if stale and now_ist.time() < give_up:
            run_backfill(platform, day, day, sources=stale)
        return None
    run_backfill(platform, day, day, sources=["cm_bhavcopy"])
    if day not in platform.market_store.dates("cm_bhavcopy") and now_ist.time() < give_up:
        return None                                        # NSE hasn't published yet: try again later
    return run_daily_cycle(platform, day)


def _recent(platform, name: str, n: int) -> list:
    ms = platform.model_store
    return [ms.load(name, v) for v in ms.versions(name)[-n:]]


def _relabel(record: dict, brief: dict) -> dict:
    """Before the not_evaluable decision existed (2026-12-04), a cycle that scored nothing was recorded as promoted."""
    scored = (brief.get("drift") or {}).get("instruments_scored")
    if record["decision"] == "promoted" and scored == 0:
        return {**record, "decision": PRE_FIX}
    if record["decision"] == "promoted" and (record.get("cold_start") or (record.get("metrics") or {}).get("cold_start")):
        return {**record, "decision": COLD_START}
    return record


def latest_briefing(platform=None) -> Optional[dict]:
    from app.platform.profile import get_platform
    platform = platform or get_platform()
    r = _recent(platform, BRIEFING, 1)
    return _relabel(r[0], r[0]) if r else None


def model_lab(platform=None, n: int = 120) -> dict:
    from app.platform.profile import get_platform
    platform = platform or get_platform()
    from app.services import adopt_service
    briefs = {b["day"]: b for b in _recent(platform, BRIEFING, n) if b["decision"] != "skipped"}
    days = []
    for x in _recent(platform, LAB, n):
        b = briefs.get(x["day"], {})
        days.append({**_relabel(x, b), "cases": len(b["cases"]) if b else None})
    return {"days": days, "events": _recent(platform, EVENTS, 30),
            "model_versions": len(platform.model_store.versions(KB)), "adopted": platform.model_store.load(adopt_service.MARK)}
