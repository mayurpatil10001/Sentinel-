"""
NSE trading holidays, downloaded from nseindia.com (never typed by hand).

    <data_dir>/calendar/nse_holidays.json
        {"fetched_at": ISO, "source": URL, "years": [2026],
         "days": {"2026-01-26": "Republic Day", ...}}

refresh_holidays() downloads the list when the stored one is missing or older
than REFRESH_DAYS, and merges it with what is stored (NSE's endpoint only
returns the current year, so earlier years are kept from earlier downloads).
If the download fails the stored list stays and the failure is recorded as
the "holidays" source status. A weekday in a year without a list, on which
no file was published, is flagged "possible holiday, unconfirmed" by the
backfill — not treated as missing data.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

import yaml

from app.ingest.fetch import SourceRefused
from app.ingest.sources import Source

REFRESH_DAYS = 30
_CALENDAR = Path(__file__).resolve().parents[2] / "config" / "calendar.yaml"
HOLIDAY_SOURCE = Source("holidays", "current", "json", lambda raw, day: (None, None), (), json_api=True,
                        description="NSE trading-holiday list (CM segment)")


def _path(data_dir) -> Path:
    return Path(data_dir) / "calendar" / "nse_holidays.json"


def load(data_dir) -> dict:
    p = _path(data_dir)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"years": [], "days": {}}


def holidays(data_dir) -> dict[date, str]:
    return {date.fromisoformat(d): desc for d, desc in load(data_dir)["days"].items()}


@lru_cache(maxsize=1)
def special_sessions() -> frozenset:
    """Short special sessions (Muhurat trading): never part of a baseline."""
    return frozenset(yaml.safe_load(_CALENDAR.read_text(encoding="utf-8")).get("special_sessions") or ())


def covered_years(data_dir) -> set[int]:
    return set(load(data_dir)["years"])


def parse(raw: bytes) -> dict[str, str]:
    """NSE holiday-master JSON → {"YYYY-MM-DD": description} for the CM (equities) segment."""
    out = {}
    for row in json.loads(raw).get("CM") or []:
        d = datetime.strptime(row["tradingDate"].strip(), "%d-%b-%Y").date()
        out[d.isoformat()] = row.get("description") or ""
    return out


def refresh_holidays(data_dir, fetcher, today: date, state=None, force: bool = False) -> str:
    """'fresh' (no download needed) | 'updated' | 'failed' (stored list kept)."""
    stored = load(data_dir)
    age = (today - date.fromisoformat(stored["fetched_at"][:10])).days if stored.get("fetched_at") else None
    if not force and age is not None and age < REFRESH_DAYS:
        return "fresh"
    try:
        raw = fetcher.fetch(HOLIDAY_SOURCE, today)
        days = parse(raw) if raw else {}
        if not days:
            raise SourceRefused("holidays: empty or missing list")
    except (SourceRefused, ValueError, KeyError) as e:
        if state is not None:
            state.set_status("holidays", "unavailable", str(e))
        return "failed"
    years = sorted(set(stored["years"]) | {int(d[:4]) for d in days})
    merged = {**stored["days"], **days}
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"fetched_at": today.isoformat(),
                             "source": HOLIDAY_SOURCE.url(today), "years": years,
                             "days": dict(sorted(merged.items()))}, indent=1), encoding="utf-8")
    if state is not None:
        state.set_status("holidays", "ok", f"{len(days)} holidays for {sorted({int(d[:4]) for d in days})}")
    return "updated"
