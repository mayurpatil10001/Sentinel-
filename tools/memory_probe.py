"""
Measure process memory across daily cycles on SYNTHETIC data (tests' Market).

    python -m tools.memory_probe [days] [instruments]

Prints RSS after each cycle and, at the end, the Python allocations that grew
most (tracemalloc) — to tell Python-object growth from native memory.
"""
import gc
import sys
import tempfile
import tracemalloc
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))


def main():
    days_n = int(sys.argv[1]) if len(sys.argv) > 1 else 40
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 1000
    import os
    tmp = Path(tempfile.mkdtemp())
    os.environ["DATABASE_URL"] = f"sqlite:///{tmp / 'alerts.db'}"
    from app.db.session import init_db
    init_db()
    from test_normality_phase_c import Market, trading_days

    from app.ingest.state import IngestState
    from app.platform.clock import FixedClock
    from app.platform.profile import build_platform
    from app.services import daily_service

    p = build_platform("laptop", data_dir=str(tmp / "d"))
    p.clock = FixedClock(datetime(2025, 3, 3, tzinfo=timezone.utc))
    st = IngestState(p.data_dir)
    mkt = Market(seed=1, n_groups=max(n // 50, 2), per_group=50)
    days = trading_days(datetime(2025, 3, 3).date(), days_n)

    def ingest(d):
        dd = mkt.day(d)
        p.market_store.write("cm_bhavcopy", d, pd.DataFrame({
            "symbol": dd.symbols, "series": "EQ", "isin": "X", "open": dd.close, "high": dd.high, "low": dd.low,
            "close": dd.close, "volume": dd.volume.astype("int64"), "turnover": dd.turnover}))
        p.market_store.write("delivery", d, pd.DataFrame({"symbol": dd.symbols, "series": "EQ",
                                                          "delivery_pct": dd.delivery_pct}))
        for s in ("cm_bhavcopy", "delivery"):
            st.record_gate(d, s, True, n, [])

    proc = psutil.Process()
    trace = os.environ.get("PROBE_TRACEMALLOC") == "1"   # very slow; only for pinpointing
    if trace:
        tracemalloc.start(1)
    snap0 = None
    for i, d in enumerate(days, 1):
        p.clock.set(datetime(d.year, d.month, d.day, 14, tzinfo=timezone.utc) + timedelta(0))
        daily_service.run_daily_cycle(p, d, ingest=ingest, verdicts=lambda: 0)
        gc.collect()
        py_mb = tracemalloc.get_traced_memory()[0] / 2**20 if trace else float('nan')
        print(f"day {i:3d} {d}  rss {proc.memory_info().rss / 2**20:7.1f} MB  python-traced {py_mb:6.1f} MB", flush=True)
        if trace and i == 10:
            snap0 = tracemalloc.take_snapshot()
    if snap0 is not None:
        top = tracemalloc.take_snapshot().compare_to(snap0, "traceback")[:8]
        print("\nlargest Python growth since day 10:")
        for stat in top:
            print(f"  +{stat.size_diff / 2**20:6.2f} MB  {stat.traceback.format()[-1].strip()[:150]}")
    p.job_runner.shutdown()


if __name__ == "__main__":
    main()
