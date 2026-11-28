"""
Backfill public NSE data into the MarketStore.

    python -m app.ingest.backfill --from 2024-01-01 --to today [--sources cm_bhavcopy,delivery] [--force]

Resumable and idempotent: a (day, source) that already has a gate result is
skipped; raw files come from the on-disk cache when present; the same input
always writes byte-identical Parquet. "current" sources (bulk/block deals,
ASM/GSM lists) have no history on NSE, so they are fetched once per run and
stored under the trading day the file is for.
"""
from __future__ import annotations

import argparse
import logging
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Iterable, Optional

from app.ingest.fetch import NSEFetcher, RawCache, SourceRefused
from app.ingest import holidays as hol
from app.ingest.quality import POSSIBLE_HOLIDAY, is_trading_day, run_gate
from app.ingest.sources import SOURCES, Source
from app.ingest.state import IngestState

logger = logging.getLogger(__name__)


def _store(platform, state, source: Source, raw: bytes, request_day: date, start: date, end: date,
           force: bool, holidays=()) -> str:
    try:
        df, day = source.parse(raw, request_day)
    except Exception as e:  # unreadable / changed schema → the day fails the gate, nothing is stored
        state.record_gate(request_day, source.name, False, 0,
                          [{"check": "schema", "passed": False, "detail": f"{type(e).__name__}: {e}"}])
        return "gate_failed"
    if day is None:
        return "empty_list"
    if not (start <= day <= end):
        return "outside_range"
    if not force and state.gate(day, source.name) is not None:
        return "done"
    passed, checks = run_gate(source, day, df, state.passed_row_counts(source.name, day), holidays)
    if passed:
        platform.market_store.write(source.name, day, df)
    state.record_gate(day, source.name, passed, len(df), checks)
    return "stored" if passed else "gate_failed"


def _raw(cache: RawCache, fetcher, source: Source, day: date) -> Optional[bytes]:
    raw = cache.get(source, day)
    if raw is None:
        raw = fetcher.fetch(source, day)
        if raw is not None:
            cache.put(source, day, raw)
    return raw


def run_backfill(platform, start: date, end: date, sources: Optional[Iterable[str]] = None,
                 fetcher=None, force: bool = False) -> dict:
    names = list(sources or SOURCES)
    unknown = set(names) - set(SOURCES)
    if unknown:
        raise ValueError(f"Unknown sources {sorted(unknown)}. Known: {sorted(SOURCES)}")
    fetcher = fetcher or NSEFetcher()
    state = IngestState(platform.data_dir)
    cache = RawCache(platform.data_dir)
    summary: dict[str, Counter] = defaultdict(Counter)
    refused: set[str] = set()
    t0 = time.monotonic()
    today = platform.clock.today_ist()
    summary["holidays"][hol.refresh_holidays(platform.data_dir, fetcher, today, state)] += 1
    holiday_days = set(hol.holidays(platform.data_dir))
    listed_years = hol.covered_years(platform.data_dir)

    def attempt(src: Source, request_day: date) -> None:
        try:
            raw = _raw(cache, fetcher, src, request_day)
        except SourceRefused as e:
            refused.add(src.name)
            state.set_status(src.name, "unavailable", str(e))
            summary[src.name]["refused"] += 1
            logger.warning("Source %s refused; not asking again this run: %s", src.name, e)
            return
        if raw is None:
            summary[src.name]["no_file"] += 1
            # No CM file on a weekday in a year without a holiday list: probably a holiday we can't confirm.
            if src.name == "cm_bhavcopy" and request_day.year not in listed_years:
                state.flag_day(request_day, POSSIBLE_HOLIDAY, "no CM bhavcopy published; no NSE holiday list for "
                               f"{request_day.year}")
            return
        result = _store(platform, state, src, raw, request_day, start, end, force, holiday_days)
        summary[src.name][result] += 1
        if result in ("stored", "done"):
            state.set_status(src.name, "ok", "")

    dated = [SOURCES[n] for n in names if SOURCES[n].history == "dated"]
    day = start
    while day <= end:
        if is_trading_day(day, holiday_days):
            for src in dated:
                if src.name in refused or not src.available_on(day):
                    continue
                if not force and state.gate(day, src.name) is not None:
                    summary[src.name]["done"] += 1
                    continue
                attempt(src, day)
        day += timedelta(days=1)

    for src in (SOURCES[n] for n in names if SOURCES[n].history == "current"):
        attempt(src, min(end, today))   # the cache key; the file says which day it's for

    out = {name: dict(c) for name, c in summary.items()}
    logger.info("Backfill %s..%s done in %.1fs: %s", start, end, time.monotonic() - t0, out)
    return out


def main(argv=None) -> int:
    from app.platform.profile import build_platform

    p = argparse.ArgumentParser(prog="python -m app.ingest.backfill", description=__doc__.split("\n\n")[0])
    p.add_argument("--from", dest="start", required=True, help="YYYY-MM-DD")
    p.add_argument("--to", dest="end", default="today", help="YYYY-MM-DD or 'today' (IST)")
    p.add_argument("--sources", default="", help=f"comma-separated, default all: {','.join(SOURCES)}")
    p.add_argument("--force", action="store_true", help="re-check days that already have a gate result")
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    platform = build_platform()
    try:
        end = platform.clock.today_ist() if a.end == "today" else date.fromisoformat(a.end)
        summary = run_backfill(platform, date.fromisoformat(a.start), end,
                               [s for s in a.sources.split(",") if s] or None, force=a.force)
    finally:
        platform.job_runner.shutdown()
    for name, counts in summary.items():
        print(f"{name:<14} " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
