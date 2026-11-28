"""
Runs the daily self-adaptation loop on the real platform: wires the loop's
injected steps to ingest (backfill + L0 gate), the MarketStore, the L1/L3
score tables, the public-data detectors and the verdict count.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, time as dtime
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import yaml

from app.ingest.quality import day_quality, learnable_days
from app.ingest.state import IngestState
from app.nirikshak_ai.daily_loop import BRIEFING, EVENTS, KB, LAB, DailyLoop, Steps
from app.nirikshak_ai.normality import FEATURES
from app.services import anomaly_service, normality_service

logger = logging.getLogger(__name__)
_CONFIG = Path(__file__).resolve().parents[2] / "config" / "daily_loop.yaml"
_run_lock = threading.Lock()


def config() -> dict:
    return yaml.safe_load(_CONFIG.read_text(encoding="utf-8")) or {}


def _verdict_count() -> int:
    """Closed alerts with an analyst outcome (the future verdicts). 0 if the alerts DB isn't reachable."""
    try:
        from app.db.models import AlertStatusEvent
        from app.db.session import SessionLocal
        db = SessionLocal()
        try:
            return db.query(AlertStatusEvent).filter(AlertStatusEvent.outcome.isnot(None)).count()
        finally:
            db.close()
    except Exception:
        return 0


def build_steps(platform, ingest: Optional[Callable[[date], None]] = None, verdicts=_verdict_count) -> Steps:
    ms = platform.market_store

    def do_ingest(day):
        if ingest is None:
            from app.ingest.backfill import run_backfill
            run_backfill(platform, day, day)
        else:
            ingest(day)
        st = IngestState(platform.data_dir)
        return {"passed": day in learnable_days(st, day, day), "quality": day_quality(st, day)}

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
                out.append((df[[f + "_pz" for f in FEATURES]].to_numpy(float), df["peer_group"].to_numpy()))
        return out

    return Steps(ingest=do_ingest, day_input=lambda d: normality_service.build_day_data(ms, d),
                 write_scores=write_scores, signals=signals, quiet_inputs=quiet_inputs, verdict_count=verdicts)


def run_daily_cycle(platform, day: Optional[date] = None, ingest=None, challenger_hook=None, verdicts=None) -> dict:
    day = day or platform.clock.today_ist()
    cfg = config()
    loop = DailyLoop(platform.model_store, platform.clock,
                     build_steps(platform, ingest, verdicts or _verdict_count),
                     config={k: v for k, v in cfg.items() if k != "schedule"},
                     calendar=normality_service.calendar_config(platform.data_dir), challenger_hook=challenger_hook)
    with _run_lock:
        out = loop.run(day)
    logger.info("Daily cycle %s: %s (%s); timing %s", day, out["decision"], "; ".join(out["reasons"]),
                out.get("timing_s"))
    return out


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
    if any(b.get("day") == day.isoformat() for b in _recent(platform, BRIEFING, 3)):
        return None                                        # already done today
    from app.ingest.backfill import run_backfill
    run_backfill(platform, day, day, sources=["cm_bhavcopy"])
    if day not in platform.market_store.dates("cm_bhavcopy") and now_ist.time() < give_up:
        return None                                        # NSE hasn't published yet: try again later
    return run_daily_cycle(platform, day)


def _recent(platform, name: str, n: int) -> list:
    ms = platform.model_store
    return [ms.load(name, v) for v in ms.versions(name)[-n:]]


def latest_briefing(platform=None) -> Optional[dict]:
    from app.platform.profile import get_platform
    platform = platform or get_platform()
    r = _recent(platform, BRIEFING, 1)
    return r[0] if r else None


def model_lab(platform=None, n: int = 120) -> dict:
    from app.platform.profile import get_platform
    platform = platform or get_platform()
    from app.services import shadow_service
    return {"days": _recent(platform, LAB, n), "events": _recent(platform, EVENTS, 30),
            "kb_versions": len(platform.model_store.versions(KB)), "shadow": shadow_service.summary(platform)}
