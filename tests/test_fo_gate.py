"""
F&O quality gate (owner decisions after the real-data backfill):
- contracts with settlement price 0 are dropped and counted, not a reason to fail the day;
- the row-count median uses every downloaded day, not only passed ones;
- 5 consecutive same-direction row-count breaks = structural change → re-baseline, KB event.
Files are built from the recorded real F&O bhavcopy (tests/fixtures/nse/20261127/), rows repeated.
"""
import io
import zipfile
from datetime import date, datetime
from pathlib import Path

import pytest

from app.ingest.backfill import run_backfill
from app.ingest.sources import SOURCES
from app.ingest.state import IngestState
from app.nirikshak_ai.daily_loop import EVENTS
from app.platform.clock import FixedClock
from app.platform.profile import build_platform

REC = Path(__file__).resolve().parent / "fixtures" / "nse" / "20261127" / "BhavCopy_NSE_FO_0_0_0_20261127_F_0000.csv.zip"
FO = SOURCES["fo_bhavcopy"]


def fo_file(n_rows: int, zero_settle: int = 0, negative: bool = False) -> bytes:
    z = zipfile.ZipFile(REC)
    name = z.namelist()[0]
    lines = z.read(name).decode().splitlines()
    head, opt = lines[0], lines[2]                         # a real RELIANCE option row
    cols = head.split(",")
    k, s = cols.index("StrkPric"), cols.index("SttlmPric")
    rows = []
    for i in range(n_rows):
        r = opt.split(",")
        r[k] = f"{1000 + i}.00"                            # unique contracts
        if i < zero_settle:
            r[s] = "0.00"
        if negative and i == n_rows - 1:
            r[s] = "-1.00"
        rows.append(",".join(r))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        out.writestr(name, "\n".join([head] + rows) + "\n")
    return buf.getvalue()


class Files:
    """Serves one generated F&O file per day; everything else is absent."""
    def __init__(self, by_day):
        self.by_day, self.calls = by_day, []

    def fetch(self, source, day):
        self.calls.append((source.name, day))
        raw = self.by_day.get(day) if source.name == "fo_bhavcopy" else None
        if raw is None:
            return None
        buf = io.BytesIO()                                 # the recorded day's rows, dated `day` like a real file
        with zipfile.ZipFile(io.BytesIO(raw)) as z, zipfile.ZipFile(buf, "w") as out:
            for n in z.namelist():
                out.writestr(n, z.read(n).replace(b"2026-11-27", day.isoformat().encode()))
        return buf.getvalue()


def days(n, start=date(2026, 9, 1)):
    from tests.test_normality_phase_c import trading_days
    return trading_days(start, n)


@pytest.fixture
def platform(tmp_path):
    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    p.clock = FixedClock(datetime(2026, 11, 28, 6))
    yield p
    p.job_runner.shutdown()


def test_zero_settlement_rows_dropped_and_counted(platform):
    d = days(1)[0]
    run_backfill(platform, d, d, sources=["fo_bhavcopy"], fetcher=Files({d: fo_file(50, zero_settle=7)}))
    g = IngestState(platform.data_dir).gate(d, "fo_bhavcopy")
    assert g["passed"] and g["rows"] == 43
    assert any(c["check"] == "zero_price_rows" and c["detail"].startswith("7 rows") for c in g["checks"])
    assert len(platform.market_store.read("fo_bhavcopy", d, d)) == 43


def test_negative_settlement_still_fails(platform):
    d = days(1)[0]
    run_backfill(platform, d, d, sources=["fo_bhavcopy"], fetcher=Files({d: fo_file(50, negative=True)}))
    g = IngestState(platform.data_dir).gate(d, "fo_bhavcopy")
    assert not g["passed"] and any(c["check"] == "prices:settle" and not c["passed"] for c in g["checks"])


def test_median_uses_every_downloaded_day(platform):
    ds = days(12)
    files = {d: fo_file(100) for d in ds[:6]}
    files.update({ds[6]: fo_file(10), ds[7]: fo_file(10)})        # 2 broken days, then back to normal
    files.update({d: fo_file(100) for d in ds[8:]})
    run_backfill(platform, ds[0], ds[-1], sources=["fo_bhavcopy"], fetcher=Files(files))
    st = IngestState(platform.data_dir)
    assert [st.gate(d, "fo_bhavcopy")["passed"] for d in ds] == [True] * 6 + [False, False] + [True] * 4
    assert 10 in st.downloaded_row_counts("fo_bhavcopy", ds[-1])  # the failed days' counts are in the median


def test_persistent_drop_is_a_structural_change(platform):
    ds = days(16)
    files = {d: fo_file(100) for d in ds[:8]}
    files.update({d: fo_file(70) for d in ds[8:]})                # contracts delisted: −30 % from day 9 on
    run_backfill(platform, ds[0], ds[-1], sources=["fo_bhavcopy"], fetcher=Files(files))
    st = IngestState(platform.data_dir)
    assert all(st.gate(d, "fo_bhavcopy")["passed"] for d in ds), [st.gate(d, "fo_bhavcopy")["checks"] for d in ds[8:13]]
    assert st.baseline_start("fo_bhavcopy") == ds[8]
    assert platform.market_store.dates("fo_bhavcopy") == ds          # the re-checked days were stored too
    ev = [platform.model_store.load(EVENTS, v) for v in platform.model_store.versions(EVENTS)]
    sc = [e for e in ev if e["type"] == "structural_change"]
    assert len(sc) == 1 and sc[0]["direction"] == "down" and sc[0]["baseline_from"] == ds[8].isoformat()
    assert sc[0]["median_before"] == 100 and sc[0]["rows_now"] == 70


def test_short_break_is_not_a_structural_change(platform):
    ds = days(14)
    files = {d: fo_file(100) for d in ds}
    for d in ds[8:12]:                                            # 4 days only
        files[d] = fo_file(70)
    run_backfill(platform, ds[0], ds[-1], sources=["fo_bhavcopy"], fetcher=Files(files))
    st = IngestState(platform.data_dir)
    assert [st.gate(d, "fo_bhavcopy")["passed"] for d in ds[8:12]] == [False] * 4
    assert st.baseline_start("fo_bhavcopy") is None
