"""
The daily cycle runs once per trading date across processes
(daily_cycle_runs claim + scheduler_lock lease). Includes a test with two
real Python processes sharing one SQLite database and one data directory.
"""
import json
import os
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from app.services import daily_service

ROOT = Path(__file__).resolve().parent.parent
D = date(2025, 3, 3)


def test_claim_rules(memory_db):
    db = memory_db()
    t0 = datetime(2026, 11, 28, 13, 0)
    ok, row = daily_service.claim_cycle(db, D, "A", t0)
    assert ok and row["owner"] == "A" and row["status"] == "running"
    ok, row = daily_service.claim_cycle(db, D, "B", t0 + timedelta(minutes=1))       # A alive
    assert not ok and row["owner"] == "A"
    ok, row = daily_service.claim_cycle(db, D, "B", t0 + daily_service.CLAIM_TTL + timedelta(seconds=1))
    assert ok and row["owner"] == "B" and "reclaimed" in row["detail"]               # A crashed (stale)
    from app.db.models import DailyCycleRun
    db.query(DailyCycleRun).update({"status": "done"})
    db.commit()
    ok, row = daily_service.claim_cycle(db, D, "C", t0 + timedelta(days=1))           # done is final
    assert not ok and row["owner"] == "B"
    db.query(DailyCycleRun).update({"status": "failed"})
    db.commit()
    ok, row = daily_service.claim_cycle(db, D, "C", t0 + timedelta(days=1))           # failed can be retried
    assert ok and row["owner"] == "C"
    assert daily_service.claim_cycle(db, D + timedelta(days=1), "C", t0)[0]           # other dates independent


def test_lease_held_elsewhere_refuses_and_releases_the_claim(memory_db, tmp_path, monkeypatch):
    import app.scheduler as sched
    from app.platform.profile import build_platform

    db = memory_db()
    assert sched.acquire_lease(db, owner="other-host:1:x")
    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    out = daily_service.run_daily_cycle(p, D, ingest=lambda d: None, verdicts=lambda: 0)
    assert out["skipped"] and "scheduler running in other-host:1:x" in out["reasons"][0]
    assert daily_service._row(memory_db(), D)["status"] == "failed"   # retryable later
    p.job_runner.shutdown()


WORKER = r"""
import json, os, sys, time
sys.path.insert(0, {root!r}); sys.path.insert(0, {tests!r})
from datetime import date, datetime
import pandas as pd
from app.db.session import init_db
init_db()
from app.ingest.state import IngestState
from app.platform.clock import FixedClock
from app.platform.profile import build_platform
from app.services import daily_service
from test_normality_phase_c import Market
p = build_platform("laptop")
p.clock = FixedClock(datetime(2025, 3, 3, 14))
day = date(2025, 3, 3)
def ingest(d):
    dd = Market(seed=1).day(d)
    p.market_store.write("cm_bhavcopy", d, pd.DataFrame({{"symbol": dd.symbols, "series": "EQ", "isin": "X",
        "open": dd.close, "high": dd.high, "low": dd.low, "close": dd.close, "volume": dd.volume.astype("int64"),
        "turnover": dd.turnover}}))
    p.market_store.write("delivery", d, pd.DataFrame({{"symbol": dd.symbols, "series": "EQ",
        "delivery_pct": dd.delivery_pct}}))
    st = IngestState(p.data_dir)
    for s in ("cm_bhavcopy", "delivery"):
        st.record_gate(d, s, True, 60, [])
    time.sleep(float(os.environ["HOLD_S"]))          # keep the claim while the other process tries
out = daily_service.run_daily_cycle(p, day, ingest=ingest, verdicts=lambda: 0)
from app import scheduler
print(json.dumps({{"owner": scheduler.OWNER, "decision": out["decision"], "reasons": out["reasons"]}}))
"""


@pytest.mark.slow
@pytest.mark.timeout(300)
def test_two_processes_one_cycle_per_date(tmp_path):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path / 'shared.db'}",
           "NIRIKSHAK_DATA_DIR": str(tmp_path / "data"), "QT_QPA_PLATFORM": "offscreen"}
    code = WORKER.format(root=str(ROOT), tests=str(ROOT / "tests"))

    def start(hold):
        return subprocess.Popen([sys.executable, "-c", code], env={**env, "HOLD_S": str(hold)}, cwd=ROOT,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def result(proc):
        out, err = proc.communicate(timeout=240)
        assert proc.returncode == 0, err[-2000:]
        return json.loads(out.strip().splitlines()[-1])

    import sqlite3
    a = start(hold=8)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:                 # wait until A has claimed the date
        try:
            with sqlite3.connect(tmp_path / "shared.db") as c:
                if c.execute("SELECT COUNT(*) FROM daily_cycle_runs").fetchone()[0]:
                    break
        except sqlite3.OperationalError:
            pass
        time.sleep(0.2)
    b = start(hold=0)                                  # tries while A is still running
    ra, rb = result(a), result(b)
    assert ra["decision"] in ("promoted", "rejected", "not_evaluable")
    assert rb["decision"] == "skipped"
    assert rb["reasons"] == [f"Daily cycle for 2025-03-03 already run by {ra['owner']}"]
    rc = result(start(hold=0))                         # after A finished: still skipped
    assert rc["reasons"] == [f"Daily cycle for 2025-03-03 already run by {ra['owner']}"]
    with sqlite3.connect(tmp_path / "shared.db") as c:
        assert c.execute("SELECT owner, status FROM daily_cycle_runs").fetchall() == [(ra["owner"], "done")]
