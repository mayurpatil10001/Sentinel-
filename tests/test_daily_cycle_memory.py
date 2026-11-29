"""
Memory stays flat across daily cycles (the real-data replay was stopped by
the OS after 236 days of slow growth). 30 synthetic fixture days; fails if
the process grows by more than 150 MB after a 10-day warm-up.
"""
from datetime import datetime, timezone

import pandas as pd
import pytest

psutil = pytest.importorskip("psutil")

GROWTH_LIMIT_MB = 150


@pytest.mark.slow
@pytest.mark.timeout(600)
def test_thirty_cycles_do_not_grow_memory(tmp_path, memory_db):
    import gc

    from app.ingest.state import IngestState
    from app.platform.clock import FixedClock
    from app.platform.profile import build_platform
    from app.services import daily_service
    from tests.test_normality_phase_c import Market, trading_days

    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    p.clock = FixedClock(datetime(2025, 3, 3, tzinfo=timezone.utc))
    st, mkt = IngestState(p.data_dir), Market(seed=2, n_groups=10, per_group=50)

    def ingest(d):
        dd = mkt.day(d)
        p.market_store.write("cm_bhavcopy", d, pd.DataFrame({
            "symbol": dd.symbols, "series": "EQ", "isin": "X", "open": dd.close, "high": dd.high, "low": dd.low,
            "close": dd.close, "volume": dd.volume.astype("int64"), "turnover": dd.turnover}))
        p.market_store.write("delivery", d, pd.DataFrame({"symbol": dd.symbols, "series": "EQ",
                                                          "delivery_pct": dd.delivery_pct}))
        for s in ("cm_bhavcopy", "delivery"):
            st.record_gate(d, s, True, 500, [])

    proc = psutil.Process()
    rss = []
    for d in trading_days(datetime(2025, 3, 3).date(), 30):
        p.clock.set(datetime(d.year, d.month, d.day, 14, tzinfo=timezone.utc))
        daily_service.run_daily_cycle(p, d, ingest=ingest, verdicts=lambda: 0)
        gc.collect()
        rss.append(proc.memory_info().rss / 2**20)
    growth = max(rss[10:]) - rss[9]
    p.job_runner.shutdown()
    p.market_store.close()
    assert growth < GROWTH_LIMIT_MB, f"memory grew {growth:.0f} MB after warm-up: {[round(x) for x in rss]}"
