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
import re
import statistics
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Iterable, Optional

from app.ingest.fetch import NSEFetcher, RawCache, SourceRefused
from app.ingest import holidays as hol
from app.ingest import rebalances
from app.ingest.quality import POSSIBLE_HOLIDAY, STRUCTURAL_DAYS, drop_zero_price_rows, is_trading_day, run_gate
from app.ingest.sources import SOURCES, Source, StaleFile
from app.ingest.state import IngestState

logger = logging.getLogger(__name__)


def _store(platform, state, source: Source, raw: bytes, request_day: date, start: date, end: date,
           force: bool, holidays=(), expected: Optional[date] = None) -> str:
    """expected: the trading day a "current" file should be for (None = any day is fine)."""
    try:
        df, day = source.parse(raw, request_day)
    except StaleFile as e:
        return _stale(platform, state, source, request_day, request_day, str(e))
    except Exception as e:  # unreadable / changed schema → the day fails the gate, nothing is stored
        state.record_gate(request_day, source.name, False, 0,
                          [{"check": "schema", "passed": False, "detail": f"{type(e).__name__}: {e}"}])
        return "gate_failed"
    if day is None:
        return "empty_list"
    if expected is not None and day < expected:
        return _stale(platform, state, source, expected, request_day, f"file is for {day}, expected {expected}")
    if not (start <= day <= end):
        return "outside_range"
    if not force and state.gate(day, source.name) is not None and source.name not in state.stale_sources(day):
        return "done"
    downloaded = len(df)
    df, drop_checks = drop_zero_price_rows(source, df)
    counts = state.downloaded_row_counts(source.name, day, since=state.baseline_start(source.name))
    passed, checks = run_gate(source, day, df, counts, holidays, downloaded)
    checks = drop_checks + checks
    if not passed and _structural_change(platform, state, source, day, checks, holidays, cache_for=raw_cache_of(platform)):
        counts = state.downloaded_row_counts(source.name, day, since=state.baseline_start(source.name))
        passed, checks = run_gate(source, day, df, counts, holidays)
        checks = drop_checks + checks
    if passed:
        platform.market_store.write(source.name, day, df)
    state.record_gate(day, source.name, passed, len(df), checks, downloaded=downloaded)
    return "stored" if passed else "gate_failed"


def _stale(platform, state, source: Source, day: date, request_day: date, detail: str) -> str:
    """The source fails its gate for `day`; the cached copy goes, so the next run downloads the file again."""
    raw_cache_of(platform).drop(source, request_day)
    state.record_gate(day, source.name, False, 0, [{"check": "trade_date", "passed": False, "detail": detail}])
    state.set_status(source.name, "stale", detail)
    logger.warning("%s: stale file (%s); it will be fetched again", source.name, detail)
    return "stale"


def raw_cache_of(platform) -> RawCache:
    return RawCache(platform.data_dir)


def _only_row_count_failed(checks: list):
    bad = [c for c in checks if not c["passed"]]
    return bad[0].get("direction") if len(bad) == 1 and bad[0]["check"] == "row_count" else None


def _structural_change(platform, state, source: Source, day: date, checks: list, holidays, cache_for) -> bool:
    """
    The row count broke the same way on STRUCTURAL_DAYS consecutive downloaded days (only the row-count
    check failing): the market's size changed (e.g. contracts delisted), not the file. Re-baseline the
    median from the first of those days, re-check and store the earlier ones, log a KB event.
    """
    direction = _only_row_count_failed(checks)
    if direction is None:
        return False
    prev = state.previous_results(source.name, day, STRUCTURAL_DAYS - 1)
    if len(prev) < STRUCTURAL_DAYS - 1 or any(_only_row_count_failed(r["checks"]) != direction for r in prev):
        return False
    start = prev[-1]["day"]
    old = state.downloaded_row_counts(source.name, start, since=state.baseline_start(source.name))
    state.set_baseline(source.name, start, f"{STRUCTURAL_DAYS} consecutive days {direction} vs the 20-day median")
    for r in reversed(prev):                        # re-check the earlier days against the new baseline
        raw = cache_for.get(source, r["day"])
        if raw is None:
            continue
        d_df, _ = source.parse(raw, r["day"])
        n_downloaded = len(d_df)
        d_df, d_drop = drop_zero_price_rows(source, d_df)
        ok, d_checks = run_gate(source, r["day"], d_df,
                                state.downloaded_row_counts(source.name, r["day"], since=start), holidays, n_downloaded)
        if ok:
            platform.market_store.write(source.name, r["day"], d_df)
        state.record_gate(r["day"], source.name, ok, len(d_df), d_drop + d_checks, downloaded=n_downloaded)
    from app.nirikshak_ai.daily_loop import EVENTS
    platform.model_store.save(EVENTS, {
        "type": "structural_change", "source": source.name, "day": day.isoformat(), "baseline_from": start.isoformat(),
        "direction": direction, "median_before": float(statistics.median(old)) if old else None,
        "rows_now": next((int(re.search(r"(\d+) rows", c["detail"]).group(1)) for c in checks
                          if c["check"] == "row_count"), None)})
    logger.warning("%s: structural change on %s (row count %s for %d days) — re-baselined from %s",
                   source.name, day, direction, STRUCTURAL_DAYS, start)
    return True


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
    rebalances.refresh(platform.data_dir, fetcher, today, state)
    holiday_days = set(hol.holidays(platform.data_dir))
    listed_years = hol.covered_years(platform.data_dir)

    def attempt(src: Source, request_day: date, expected: Optional[date] = None) -> None:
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
        result = _store(platform, state, src, raw, request_day, start, end, force, holiday_days, expected)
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
                if not force and state.gate(day, src.name) is not None and src.name not in state.stale_sources(day):
                    summary[src.name]["done"] += 1
                    continue
                attempt(src, day)
        day += timedelta(days=1)

    latest = today                       # "current" files should be for the latest trading day
    while not is_trading_day(latest, holiday_days):
        latest -= timedelta(days=1)
    for src in (SOURCES[n] for n in names if SOURCES[n].history == "current"):
        attempt(src, min(end, today), latest if end >= latest else None)   # min(...) is the cache key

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
