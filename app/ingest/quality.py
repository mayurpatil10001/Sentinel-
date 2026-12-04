"""
L0 data-quality gate. If the gate fails, nothing learns from that day: the
partition is not written, and learnable_days() leaves the day out. Scoring
can still use earlier knowledge; the UI shows "data quality: degraded".

Checks (each recorded with its result):
  calendar     the day is a weekday and not a listed NSE holiday
  non_empty    at least one row (except lists that may legitimately be empty)
  row_count    whole-market sources: within ±tolerance of the 20-day median
               (skipped, and passing, until 5 earlier good days exist)
  unique_keys  no duplicate key rows
  prices       price columns > 0 where present
"""
from __future__ import annotations

import statistics
from datetime import date
from typing import Iterable

import pandas as pd

from app.ingest.holidays import special_sessions
from app.ingest.sources import LEARNING_SOURCES, SOURCES, Source
from app.ingest.state import IngestState
from data.ingest.nse_bhavcopy import _sources

MIN_HISTORY = 5
POSSIBLE_HOLIDAY = "possible_holiday_unconfirmed"
MAY_BE_EMPTY = {"bulk_deals", "block_deals", "price_bands", "asm", "gsm", "announcements",
                "shareholding_filings", "sast"}


def is_trading_day(day: date, holidays=()) -> bool:
    """Weekday and not in `holidays` (the downloaded NSE list, see app/ingest/holidays.py)."""
    return day.weekday() < 5 and day not in holidays


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"check": name, "passed": bool(ok), "detail": detail}


def run_gate(source: Source, day: date, df: pd.DataFrame, earlier_counts: Iterable[int],
             holidays=(), downloaded_rows=None) -> tuple[bool, list]:
    """downloaded_rows: rows before zero-price rows were dropped (the row-count check compares like with like)."""
    trading = is_trading_day(day, holidays)
    checks = [_check("calendar", trading, "weekday, not a listed holiday" if trading else "not an NSE trading day")]
    n = len(df)
    checks.append(_check("non_empty", n > 0 or source.name in MAY_BE_EMPTY, f"{n} rows"))

    if source.full_market:
        counts = list(earlier_counts)
        tol = float((_sources().get("row_count_tolerance") or {}).get(source.name, 0.10))
        if len(counts) < MIN_HISTORY:
            checks.append(_check("row_count", True, f"skipped: {len(counts)} earlier good days (< {MIN_HISTORY})"))
        else:
            med = statistics.median(counts)
            m = n if downloaded_rows is None else downloaded_rows
            ok = abs(m - med) <= tol * med
            c = _check("row_count", ok, f"{m} rows vs 20-day median {med:g} (±{tol:.0%})")
            if not ok:
                c["direction"] = "down" if m < med else "up"
            checks.append(c)

    if source.key and n:
        dup = int(df.duplicated(subset=list(source.key)).sum())
        checks.append(_check("unique_keys", dup == 0, f"{dup} duplicate rows on {list(source.key)}"))

    for col in source.prices:
        if col in df and n:
            vals = pd.to_numeric(df[col], errors="coerce")
            bad = int((vals.notna() & (vals <= 0)).sum())
            checks.append(_check(f"prices:{col}", bad == 0, f"{bad} rows with {col} <= 0"))

    return all(c["passed"] for c in checks), checks


# Rows whose price is exactly 0 mean nothing traded (e.g. F&O contracts with no settlement price):
# dropped and counted, not a reason to fail the day. Negative prices still fail.
ZERO_PRICE_DROP = {"fo_bhavcopy": ("settle",)}
STRUCTURAL_DAYS = 5      # consecutive same-direction row-count breaks = a structural change → re-baseline


def drop_zero_price_rows(source: Source, df: pd.DataFrame) -> tuple[pd.DataFrame, list]:
    cols = [c for c in ZERO_PRICE_DROP.get(source.name, ()) if c in df]
    if not cols or df.empty:
        return df, []
    zero = pd.concat([pd.to_numeric(df[c], errors="coerce") == 0 for c in cols], axis=1).any(axis=1)
    n = int(zero.sum())
    return (df[~zero].reset_index(drop=True),
            [_check("zero_price_rows", True, f"{n} rows with {'/'.join(cols)} = 0 dropped (nothing traded)")])


def learnable_days(state: IngestState, start: date, end: date, required=LEARNING_SOURCES) -> list[date]:
    """Days in [start, end] on which every required source passed the gate (special short sessions left out)."""
    days = None
    for s in required:
        passed = {d for d in state.passed_days(s) if start <= d <= end}
        days = passed if days is None else days & passed
    return sorted((days or set()) - special_sessions())


def day_quality(state: IngestState, day: date, required=LEARNING_SOURCES) -> str:
    """'ok' | 'possible holiday, unconfirmed' | 'degraded' (a required source failed or is missing)."""
    results = [state.gate(day, s) for s in required]
    if all(r and r["passed"] for r in results):
        return "ok"
    if state.day_flag(day) == POSSIBLE_HOLIDAY:
        return "possible holiday, unconfirmed"
    return "degraded"


__all__ = ["run_gate", "learnable_days", "day_quality", "is_trading_day", "SOURCES"]
