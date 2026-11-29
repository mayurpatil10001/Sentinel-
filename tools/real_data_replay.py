"""
Replay the daily cycle over every real trading day already ingested, in order.

    NIRIKSHAK_DATA_DIR=var/nirikshak DATABASE_URL=sqlite:///var/real_run_alerts.db \\
        python -m tools.real_data_replay

Uses the stored files only (no downloads): a day is replayed if the backfill
recorded a CM-bhavcopy gate result for it. Resumable: the daily-cycle claim
table and the KB skip days already done. One JSON line per day goes to
<data_dir>/replay/briefings.jsonl for tools/real_data_report.py.
"""
from __future__ import annotations

import gc
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.db.session import init_db
from app.ingest.state import IngestState
from app.platform.clock import FixedClock
from app.platform.profile import build_platform
from app.services import daily_service


def main() -> int:
    import argparse
    import shutil
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true",
                    help="delete the replay's OUTPUTS first (AI stores/KB, residuals, anomaly, briefings, cycle "
                         "claims); downloaded files, market data and gate results are kept")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db()
    p = build_platform()
    if args.fresh:
        from app.db.models import DailyCycleRun
        from app.db.session import SessionLocal
        p.job_runner.shutdown()
        root = Path(p.data_dir)
        targets = [*root.glob("ai_stores.db*"), root / "market" / "residuals", root / "market" / "anomaly",
                   root / "replay", root / "shadow"]
        for t in targets:
            if t.is_dir():
                shutil.rmtree(t)
                print("removed", t)
            elif t.exists():
                t.unlink()
                print("removed", t)
        db = SessionLocal()
        n = db.query(DailyCycleRun).delete()
        db.commit()
        db.close()
        print(f"removed {n} daily-cycle claims")
        p = build_platform()
    p.clock = FixedClock(datetime(2024, 1, 1, tzinfo=timezone.utc))
    days = [r["day"] for r in IngestState(p.data_dir).results("cm_bhavcopy")]
    out = Path(p.data_dir) / "replay" / "briefings.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    import psutil
    proc = psutil.Process()
    mem_log = out.parent / "memory.csv"
    if not mem_log.exists():
        mem_log.write_text("day,rss_mb,decision\n", encoding="utf-8")
    t0 = time.monotonic()
    for i, d in enumerate(days, 1):
        p.clock.set(datetime(d.year, d.month, d.day, 14, 0, tzinfo=timezone.utc))      # 19:30 IST
        b = daily_service.run_daily_cycle(p, d, ingest=lambda _d: None, verdicts=lambda: 0)
        if not b.get("skipped"):
            with open(out, "a", encoding="utf-8") as f:
                f.write(json.dumps(b, default=str) + "\n")
            gc.collect()
            rss = proc.memory_info().rss / 2**20
            with open(mem_log, "a", encoding="utf-8") as f:       # process memory after every replayed day
                f.write(f"{d.isoformat()},{rss:.1f},{b['decision']}\n")
            print(f"{d} {b['decision']} rss {rss:.0f} MB", flush=True)
        if i % 20 == 0 or i == len(days):
            print(f"{i}/{len(days)} {d} {b['decision']} elapsed {timedelta(seconds=int(time.monotonic() - t0))}",
                  flush=True)
    p.job_runner.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
