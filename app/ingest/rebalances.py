"""
Index rebalance days from official notices (never typed by hand), refreshed monthly like the holiday list.

    nse_indices   NSE Indices press releases: replacements in NIFTY equity indices. Each day applies to the named stocks.
    msci          MSCI's list of the next eight review dates, and its press releases for the last two reviews.

    <data_dir>/calendar/index_rebalances.json
        {"sources": {name: {"fetched_at", "covers_from", "tried_at"}},
         "changes": [{"source", "day", "title", "url", "symbols"}]}

`day` is the last trading session before the change takes effect: that is when index funds trade. A failed source keeps
what is stored and is tried again the next day. Notices about fixed income, IPO and SME indices and about demergers
are not read.
"""
from __future__ import annotations

import io
import json
import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

from app.ingest import holidays as hol
from app.ingest.fetch import SourceRefused
from data.ingest.nse_bhavcopy import _sources

logger = logging.getLogger(__name__)
REFRESH_DAYS = 30
FIRST_WINDOW, NOTICE_LEAD = timedelta(days=120), timedelta(days=60)     # notices come up to ~7 weeks before the change
WANTED = re.compile(r"^(replacements?|inclusions?|exclusions?) (in|from) ", re.I)
SKIPPED = re.compile(r"\b(IPO|SME|Fixed Income)\b", re.I)
DAY = r"([A-Z][a-z]+ \d{1,2}, ?\d{4})"
TABLE_ROW = re.compile(r"^\d+ .+ ([A-Z0-9&-]*[A-Z][A-Z0-9&-]*) *$", re.M)


def _path(data_dir) -> Path:
    return Path(data_dir) / "calendar" / "index_rebalances.json"


def load(data_dir) -> dict:
    p = _path(data_dir)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"sources": {}, "changes": []}


def _get(fetcher, url: str, today: date, json_api: bool = False):
    return fetcher.fetch(SimpleNamespace(name="index_rebalances", json_api=json_api, url=lambda _day: url), today)


def _text(raw: bytes) -> str:
    from pypdf import PdfReader
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(raw)).pages)


def _days(pattern: str, text: str) -> list[date]:
    return [datetime.strptime(d.replace(",", ", ").replace("  ", " "), "%B %d, %Y").date()
            for d in re.findall(pattern, " ".join(text.split()))]


def _session_before(day: date, holidays) -> date:
    day -= timedelta(days=1)
    while day.weekday() >= 5 or day in holidays:
        day -= timedelta(days=1)
    return day


def _nse(changes: list, meta: dict, fetcher, today: date, holidays) -> str:
    """Adds to `changes` as it goes, so a refusal half-way keeps what was read. Returns covers_from."""
    last = meta.get("fetched_at")
    start = date.fromisoformat(last) - timedelta(days=7) if last else today - FIRST_WINDOW
    url = _sources()["index_rebalances"]["nse_indices"].format(start=f"{start:%d-%m-%Y}", end=f"{today:%d-%m-%Y}")
    raw = _get(fetcher, url, today, json_api=True)
    if raw is None:
        raise SourceRefused("no press-release list")
    known = {c["url"] for c in changes}
    for row in json.loads(raw):
        c = row["content"]
        title = re.sub(r"<[^>]*>", " ", c.get("body") or "").strip()
        if c.get("title") != "NSE Indices" or not WANTED.search(title) or SKIPPED.search(title):
            continue
        # the list names the file on nseindia.in; the archive host is fixed here, never taken from the answer
        pdf = "https://nsearchives.nseindia.com" + urlparse(c["field_file_attachement"]["url"]).path
        if pdf in known:
            continue
        raw_pdf = _get(fetcher, pdf, today)
        if raw_pdf is None:
            raise SourceRefused(f"missing notice {pdf}")
        text = _text(raw_pdf)
        days, symbols = _days(rf"close of {DAY}", text), sorted(set(TABLE_ROW.findall(text)))
        if not days or not symbols:
            raise ValueError(f"unreadable notice {pdf}")
        changes += [{"source": "nse_indices", "day": d.isoformat(), "title": title, "url": pdf, "symbols": symbols}
                    for d in sorted(set(days))]
    return meta.get("covers_from") or (start + NOTICE_LEAD).isoformat()


def _msci(changes: list, meta: dict, fetcher, today: date, holidays) -> str:
    cfg = _sources()["index_rebalances"]
    raw = _get(fetcher, cfg["msci_dates"], today)
    upcoming = _days(rf"Effective date: {DAY}", _text(raw)) if raw else []
    if not upcoming:
        raise ValueError("no review dates in MSCI's list")
    found = {_session_before(d, holidays): cfg["msci_dates"] for d in upcoming}
    month = today.replace(day=1)
    reviews = []
    while len(reviews) < 2:                               # MSCI reviews its indexes in Feb, May, Aug and Nov
        if month.month % 3 == 2:
            reviews.append(cfg["msci_review"].format(month=f"{month:%b%y}"))
        month = (month - timedelta(days=1)).replace(day=1)
    for url in reviews:
        raw = _get(fetcher, url, today)                   # None = this month's review isn't out yet
        for d in _days(rf"as of the close of {DAY}", _text(raw)) if raw else []:
            found[_session_before(d + timedelta(days=1), holidays)] = url
    # MSCI may move future dates, so those are replaced; past ones are kept
    changes[:] = [c for c in changes if c["source"] != "msci" or
                  (c["day"] <= today.isoformat() and date.fromisoformat(c["day"]) not in found)]
    changes += [{"source": "msci", "day": d.isoformat(), "title": "MSCI index review", "url": u, "symbols": []}
                for d, u in sorted(found.items())]
    return min(c["day"] for c in changes if c["source"] == "msci")


def refresh(data_dir, fetcher, today: date, state=None) -> None:
    """Download each source that is older than REFRESH_DAYS; at most one try a day. Never raises for a failed source."""
    data, holidays, tried = load(data_dir), hol.holidays(data_dir), []
    for name, read in (("nse_indices", _nse), ("msci", _msci)):
        meta = data["sources"].setdefault(name, {})
        last = meta.get("fetched_at")
        if meta.get("tried_at") == today.isoformat() or (last and (today - date.fromisoformat(last)).days < REFRESH_DAYS):
            continue
        meta["tried_at"] = today.isoformat()
        try:
            meta["covers_from"] = read(data["changes"], meta, fetcher, today, holidays)
            meta["fetched_at"] = today.isoformat()
            tried.append(f"{name}: ok")
        except Exception as e:
            logger.warning("Index rebalance days from %s not refreshed: %s", name, e)
            tried.append(f"{name}: {e}")
    if not tried:
        return
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".part")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(p)
    if state is not None:
        state.set_status("index_rebalances", "ok" if all(t.endswith(": ok") for t in tried) else "unavailable", "; ".join(tried))
