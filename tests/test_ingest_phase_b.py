"""
tests/test_ingest_phase_b.py
============================
Architecture Phase B: public NSE ingestion into the MarketStore, the L0
quality gate, polite fetching, resumable/idempotent backfill. Recorded real
files (tests/fixtures/nse/20261127/, trimmed) — no network.
"""
import hashlib
import shutil
import zipfile
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import pytest

from app.ingest.backfill import run_backfill
from app.ingest.fetch import DirectoryFetcher, NSEFetcher, RawCache, SourceRefused
from app.ingest.quality import day_quality, learnable_days, run_gate
from app.ingest.sources import SOURCES
from app.ingest.state import IngestState
from app.platform.clock import FixedClock
from app.platform.profile import build_platform

REC = Path(__file__).resolve().parent / "fixtures" / "nse" / "20261127"
DAY = date(2026, 11, 27)
WEEK = [date(2026, 11, d) for d in (23, 24, 25, 26, 27)]       # Mon..Fri


@pytest.fixture
def platform(tmp_path):
    p = build_platform("laptop", data_dir=str(tmp_path / "data"))
    p.clock = FixedClock(datetime(2026, 11, 28, 6, 0))       # Saturday 11:30 IST
    yield p
    p.job_runner.shutdown()


@pytest.fixture
def files(tmp_path):
    """The recorded day, copied under each weekday with that day's trade date inside the dated files."""
    root = tmp_path / "files"
    for d in WEEK:
        dst = root / d.strftime("%Y%m%d")
        shutil.copytree(REC, dst)
        for f in list(dst.iterdir()):           # rename date-stamped files to that day
            new = f.name.replace("20261127", d.strftime("%Y%m%d")).replace("27112026", d.strftime("%d%m%Y"))
            f.rename(dst / new)
            _redate(dst / new, d)
    return root


def _redate(path: Path, d: date) -> None:
    swap = lambda b: b.replace(b"2026-11-27", d.isoformat().encode()).replace(b"27-Nov-2026", d.strftime("%d-%b-%Y").encode())
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as z:
            inner = {n: swap(z.read(n)) for n in z.namelist()}
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for n, b in inner.items():
                z.writestr(n, b)
    elif path.name.startswith("sec_bhavdata"):
        path.write_bytes(swap(path.read_bytes()))


def _parquet_hashes(p) -> dict:
    return {str(f.relative_to(p.data_dir)): hashlib.sha256(f.read_bytes()).hexdigest()
            for f in sorted((p.data_dir / "market").rglob("*.parquet"))}


# ── parsers on the recorded files ─────────────────────────────────────────────

@pytest.mark.parametrize("name,rows,check", [
    ("cm_bhavcopy", 4, lambda df: set(df.symbol) == {"INFY", "RELIANCE", "SBIN", "TCS"}),
    ("fo_bhavcopy", 4, lambda df: set(df.instrument) == {"STF", "STO", "IDF"} and df.oi.max() == 57210000),
    ("delivery", 5, lambda df: df.set_index("symbol").loc["21STCENMGM", "delivery_pct"] != df.set_index(
        "symbol").loc["21STCENMGM", "delivery_pct"] and df.set_index("symbol").loc["TCS", "delivery_pct"] > 0),
    ("bulk_deals", 4, lambda df: set(df.side) == {"BUY"} and df.quantity.min() > 0),
    ("block_deals", 3, lambda df: set(df.symbol) == {"IGIL"}),
    ("price_bands", 6, lambda df: "No Band" in set(df.band_from) and df.band_to_pct.max() == 20),
    ("asm", 4, lambda df: set(df.list) == {"LTASM", "STASM"}),   # 5 rows, one exact repeat dropped
    ("gsm", 3, lambda df: df.stage.notna().all()),
    ("announcements", 3, lambda df: df.category.notna().all()),
])
def test_each_recorded_source_parses(name, rows, check):
    src = SOURCES[name]
    raw = DirectoryFetcher(REC.parent).fetch(src, DAY)
    assert raw is not None, f"no recorded file for {name}"
    df, content_day = src.parse(raw, DAY)
    assert len(df) == rows and "date" not in df.columns and check(df)
    assert content_day == DAY                     # 'current' sources read it from the file


# ── backfill ──────────────────────────────────────────────────────────────────

def test_backfill_is_idempotent_and_resumable(platform, files):
    fetcher = DirectoryFetcher(files)
    first = run_backfill(platform, WEEK[0], WEEK[-1], fetcher=fetcher)
    assert first["cm_bhavcopy"] == {"stored": 5} and first["delivery"] == {"stored": 5}
    assert first["bulk_deals"] == {"stored": 1} and first["asm"] == {"stored": 1}
    h1 = _parquet_hashes(platform)
    assert len(h1) == 7 * 5 + 4                  # 7 dated sources × 5 days + 4 current sources × 1

    calls_before = len(fetcher.calls)
    second = run_backfill(platform, WEEK[0], WEEK[-1], fetcher=fetcher)
    assert second["cm_bhavcopy"] == {"done": 5} and second["asm"] == {"done": 1}
    assert _parquet_hashes(platform) == h1       # identical Parquet files
    dated_calls = [c for c in fetcher.calls[calls_before:] if c[0] in SOURCES and SOURCES[c[0]].history == "dated"]
    assert dated_calls == []                     # resumable: nothing re-fetched

    third = run_backfill(platform, WEEK[0], WEEK[-1], fetcher=DirectoryFetcher(files / "missing"), force=True)
    assert third["cm_bhavcopy"] == {"stored": 5} # raw cache only — never re-downloaded
    assert _parquet_hashes(platform) == h1       # forced rewrite → byte-identical


def test_broken_day_fails_gate_and_is_excluded_from_learning(platform, files):
    bad = files / "20261125"
    # CM: unreadable zip. Delivery: a negative close price on an otherwise good file.
    (bad / "BhavCopy_NSE_CM_0_0_0_20261125_F_0000.csv.zip").write_bytes(b"not a zip")
    dl = bad / "sec_bhavdata_full_25112026.csv"
    dl.write_text(dl.read_text().replace("1123.90, 1131.46", "-1123.90, 1131.46"), encoding="utf-8")  # SBIN close

    run_backfill(platform, WEEK[0], WEEK[-1], fetcher=DirectoryFetcher(files))
    state = IngestState(platform.data_dir)
    assert date(2026, 11, 25) not in platform.market_store.dates("cm_bhavcopy")
    assert date(2026, 11, 25) not in platform.market_store.dates("delivery")
    cm, dlv = state.gate(date(2026, 11, 25), "cm_bhavcopy"), state.gate(date(2026, 11, 25), "delivery")
    assert not cm["passed"] and cm["checks"][0]["check"] == "schema"
    assert not dlv["passed"] and any(c["check"] == "prices:close" and not c["passed"] for c in dlv["checks"])
    assert learnable_days(state, WEEK[0], WEEK[-1]) == [d for d in WEEK if d != date(2026, 11, 25)]
    assert day_quality(state, date(2026, 11, 25)) == "degraded" and day_quality(state, DAY) == "ok"


def test_weekends_and_pre_udiff_fo_days_are_not_requested(platform, files):
    fetcher = DirectoryFetcher(files)
    run_backfill(platform, date(2024, 7, 5), date(2024, 7, 8), sources=["fo_bhavcopy", "cm_bhavcopy"],
                 fetcher=fetcher)
    asked = {(n, d) for n, d in fetcher.calls}
    assert ("fo_bhavcopy", date(2024, 7, 5)) not in asked          # F&O ingest starts with UDiFF
    assert ("cm_bhavcopy", date(2024, 7, 6)) not in asked          # Saturday
    assert {("cm_bhavcopy", date(2024, 7, 5)), ("cm_bhavcopy", date(2024, 7, 8)),
            ("fo_bhavcopy", date(2024, 7, 8))} <= asked


def test_refusing_source_is_marked_unavailable_and_not_asked_again(platform, files):
    class Refusing(DirectoryFetcher):
        def fetch(self, source, day):
            if source.name == "announcements":
                self.calls.append((source.name, day))
                raise SourceRefused("announcements: HTTP 403")
            return super().fetch(source, day)

    f = Refusing(files)
    out = run_backfill(platform, WEEK[0], WEEK[-1], fetcher=f)
    assert out["announcements"] == {"refused": 1} and out["cm_bhavcopy"] == {"stored": 5}
    assert [c for c in f.calls if c[0] == "announcements"] == [("announcements", WEEK[0])]
    st = IngestState(platform.data_dir).status("announcements")
    assert st["state"] == "unavailable" and "403" in st["detail"]


# ── L0 gate ───────────────────────────────────────────────────────────────────

def test_row_count_gate_uses_20_day_median():
    src = SOURCES["cm_bhavcopy"]
    df = pd.DataFrame({"symbol": [f"S{i}" for i in range(80)], "series": "EQ", "open": 1.0, "high": 1.0,
                       "low": 1.0, "close": 1.0})
    ok, checks = run_gate(src, DAY, df, [100] * 3)
    assert ok and "skipped" in next(c for c in checks if c["check"] == "row_count")["detail"]
    ok, checks = run_gate(src, DAY, df, [100] * 20)                 # 80 vs 100: outside ±10%
    assert not ok and not next(c for c in checks if c["check"] == "row_count")["passed"]
    ok, _ = run_gate(src, DAY, df, [85] * 20)
    assert ok
    ok, checks = run_gate(src, date(2026, 11, 28), df, [80] * 20)  # Saturday
    assert not ok and not checks[0]["passed"]
    dup = pd.concat([df, df.iloc[:1]])
    assert not run_gate(src, DAY, dup, [81] * 20)[0]


# ── polite fetching ───────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, code, body=b"x"):
        self.status_code, self.content = code, body


class _FakeSession:
    def __init__(self, codes):
        self.codes, self.urls, self.headers = list(codes), [], []
        self._session = self

    def _ensure_cookies(self):
        pass

    def get(self, url, timeout=None, headers=None):
        self.urls.append(url)
        self.headers.append(headers)
        return _Resp(self.codes.pop(0))


def test_fetcher_404_none_403_refused_and_no_brotli_for_json():
    s = _FakeSession([404, 403, 200])
    f = NSEFetcher(session=s, min_interval_s=0)
    assert f.fetch(SOURCES["delivery"], DAY) is None
    with pytest.raises(SourceRefused, match="403"):
        f.fetch(SOURCES["price_bands"], DAY)
    assert f.fetch(SOURCES["asm"], DAY) == b"x"
    assert "br" not in s.headers[-1]["Accept-Encoding"]


def test_fetcher_waits_between_requests_to_one_host():
    import time

    s = _FakeSession([200, 200])
    f = NSEFetcher(session=s, min_interval_s=0.3)
    t = time.monotonic()
    f.fetch(SOURCES["delivery"], DAY)
    f.fetch(SOURCES["price_bands"], DAY)             # same host (nsearchives)
    assert time.monotonic() - t >= 0.29


def test_raw_cache_roundtrip(tmp_path):
    c = RawCache(tmp_path)
    assert c.get(SOURCES["bulk_deals"], DAY) is None
    c.put(SOURCES["bulk_deals"], DAY, b"abc")
    assert c.get(SOURCES["bulk_deals"], DAY) == b"abc"
    assert c.path(SOURCES["bulk_deals"], DAY).name == "2026-11-27.csv"


# ── Sources view data ─────────────────────────────────────────────────────────

def test_source_overview_reports_freshness_gate_and_rows(platform, files):
    from app.services.ingest_service import source_overview

    empty = {r["source"]: r for r in source_overview(platform)["sources"]}
    assert empty["cm_bhavcopy"]["gate"] == "no data yet" and empty["cm_bhavcopy"]["latest_day"] is None
    (files / "20261127" / "BhavCopy_NSE_CM_0_0_0_20261127_F_0000.csv.zip").write_bytes(b"broken")
    run_backfill(platform, WEEK[0], WEEK[-1], fetcher=DirectoryFetcher(files))
    rows = {r["source"]: r for r in source_overview(platform)["sources"]}
    cm = rows["cm_bhavcopy"]
    assert cm["latest_day"] == "2026-11-26" and cm["days_stored"] == 4 and cm["rows_latest"] == 4
    assert cm["gate"] == "failed: schema" and cm["days_failed"] == 1 and cm["used_for_learning"]
    assert rows["bulk_deals"]["history"] == "latest only" and rows["bulk_deals"]["availability"] == "ok"
