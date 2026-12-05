"""
Replay the daily cycle over every real trading day already ingested, in order.

    NIRIKSHAK_DATA_DIR=var/nirikshak DATABASE_URL=sqlite:///var/replay_alerts_2024_2026.db \\
        python -m tools.real_data_replay

DATABASE_URL must be set and must not be the desktop's live database or the API server's ./sentinel_dev.db
(the 2024-2026 replay once wrote 13,052 alerts into sentinel_dev.db because it was not set). The target database
is stamped with a `replay_marker` table, so the desktop's first-launch import refuses it.

Uses the stored files only (no downloads): a day is replayed if the backfill
recorded a CM-bhavcopy gate result for it. Resumable: the daily-cycle claim
table and the KB skip days already done. One JSON line per day goes to
<data_dir>/replay/briefings.jsonl for tools/real_data_report.py.
"""
from __future__ import annotations

import gc
import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from app.ingest.state import IngestState
from app.platform.clock import FixedClock
from app.platform.profile import build_platform
from app.services import daily_service


def _sqlite_path(url: str) -> Optional[Path]:
    return Path(url.split(":///", 1)[1]).resolve() if url.startswith("sqlite:///") else None


def check_database_url(url: Optional[str]) -> str:
    """The replay's DATABASE_URL, or SystemExit when it is missing or names a database the app uses."""
    if not url:
        raise SystemExit("Refusing to start: set DATABASE_URL explicitly, e.g. "
                         "DATABASE_URL=sqlite:///var/replay_alerts_2024_2026.db (never the app's live database).")
    from desktop.legacy_import import LEGACY_NAME
    from desktop.settings import load_settings
    path = _sqlite_path(url)
    used = {Path(load_settings().db_path).resolve(), (Path.cwd() / LEGACY_NAME).resolve(),
            (Path(__file__).resolve().parents[1] / LEGACY_NAME).resolve()}
    if path is not None and path in used:
        raise SystemExit(f"Refusing to start: DATABASE_URL points at {path}, a database the app uses. "
                         "Use a separate file such as var/replay_alerts_2024_2026.db.")
    return url


def main() -> int:
    import argparse
    import shutil
    ap = argparse.ArgumentParser()
    ap.add_argument("--fresh", action="store_true",
                    help="delete the replay's OUTPUTS first (AI stores/KB, residuals, anomaly, briefings, cycle "
                         "claims); downloaded files, market data and gate results are kept")
    args = ap.parse_args()
    url = check_database_url(os.environ.get("DATABASE_URL"))
    print(f"Replay alerts go to: {url}", flush=True)
    from app.db.session import engine, init_db
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    init_db()
    from sqlalchemy import text
    with engine.begin() as con:                  # the legacy first-launch import refuses any database carrying this
        con.execute(text("CREATE TABLE IF NOT EXISTS replay_marker (started_at TEXT NOT NULL)"))
        con.execute(text("INSERT INTO replay_marker VALUES (:t)"), {"t": datetime.now(timezone.utc).isoformat()})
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
