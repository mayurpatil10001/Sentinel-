"""
Disclosures that need more than one request per day: holders from shareholding-pattern filings, and filling the raw
cache for past days from date-range requests.

    python -m app.ingest.disclosures --from 2024-01-01        # SAST and filing lists for past days

Each filing's XBRL file names the promoter group and the public holders of 1 % or more. Files also have fields for tax
IDs (PAN): those are blanked before the file is cached and are never parsed. A refusal marks the source unavailable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from app.ingest.fetch import NSEFetcher, RawCache, SourceRefused
from app.ingest.sources import SOURCES, _nse_day, _records
from app.ingest.state import IngestState

logger = logging.getLogger(__name__)
PAN = re.compile(r"[A-Z]{5}(?=[A-Z]*[0-9])[0-9IOSB]{4}[A-Z](?![A-Z])")      # also misprinted ones (a letter for a digit)
MIN_PUBLIC_PCT = 1.0
HOLDER_COLUMNS = ["symbol", "quarter_end", "record_id", "holder_name", "category", "promoter", "pct", "source_url"]
BACKLOG_DAYS = 120
DEALS = ("bulk_deals", "block_deals", "sast")


def without_pan(text: str) -> str:
    return PAN.sub(" ", text)


def parse_holders(xml: str) -> list[dict]:
    """Named holders: promoter group, and public holders of at least 1 %."""
    values = {(tag, ctx): v.strip() for tag, ctx, v in
              re.findall(r'<in-bse-shp:(\w+) contextRef="([^"]+)"[^>]*>([^<]*)<', xml)}
    out = []
    for (tag, ctx), name in values.items():
        if tag != "NameOfTheShareholder" or not name:
            continue
        pct = values.get(("ShareholdingAsAPercentageOfTotalNumberOfShares", ctx.removeprefix("D_")))
        pct = float(pct) * 100 if pct else None
        promoter = ("TypeOfPromoterShareholding", ctx) in values
        if promoter or (pct or 0) >= MIN_PUBLIC_PCT:
            out.append({"holder_name": name, "category": ctx.removeprefix("D_").split("_Context")[0],
                        "promoter": promoter, "pct": pct})
    return out


def ingest_holders(platform, day: date, limit: int, fetcher=None) -> int:
    """
    Read up to `limit` filings not read before, stocks with recent deals first, and store their holders under `day` (the
    day we learned them). Returns the number of filings read.
    """
    ms = platform.market_store
    if day in ms.dates("shareholders"):
        return 0
    since = day - timedelta(days=BACKLOG_DAYS)
    filings = ms.read("shareholding_filings", since, day)
    if filings.empty:
        return 0
    seen = ms.read("shareholders", since, day, columns=["record_id"])
    todo = filings[(filings["xbrl_url"] != "") & ~filings["record_id"].isin(set(seen.get("record_id", [])))]
    todo = todo.sort_values(["date", "record_id"]).drop_duplicates("symbol", keep="last")
    active = {s for ds in DEALS for s in ms.read(ds, since, day, columns=["symbol"]).get("symbol", [])}
    todo = todo.assign(first=todo["symbol"].isin(active)).sort_values(["first", "date", "symbol"], ascending=[False, False, True])
    cache = Path(platform.data_dir) / "raw" / "shareholding_xbrl"
    cache.mkdir(parents=True, exist_ok=True)
    fetcher, rows, n = fetcher or NSEFetcher(), [], 0
    for f in todo.head(limit).to_dict("records"):
        path = cache / f"{hashlib.sha256(f['xbrl_url'].encode()).hexdigest()[:24]}.xml"
        if not path.exists():
            try:
                raw = fetcher.fetch_url(f["xbrl_url"], "shareholding_filings")
            except SourceRefused as e:
                IngestState(platform.data_dir).set_status("shareholding_filings", "unavailable", str(e))
                break
            path.write_text(without_pan((raw or b"").decode("utf-8", "replace")), encoding="utf-8")
        n += 1
        holders = parse_holders(path.read_text(encoding="utf-8")) or [{"holder_name": "", "category": "", "promoter": False, "pct": None}]
        rows += [{"symbol": f["symbol"], "quarter_end": f["quarter_end"], "record_id": f["record_id"],
                  "source_url": f["xbrl_url"], **h} for h in holders]          # an empty name marks the filing as read
    if n:
        ms.write("shareholders", day, pd.DataFrame(rows, columns=HOLDER_COLUMNS))
    return n


def prefill(platform, name: str, start: date, end: date, fetcher=None) -> int:
    """Past days of a dated disclosure source: one request per month, split into the per-day raw files backfill reads."""
    source, cache, fetcher = SOURCES[name], RawCache(platform.data_dir), fetcher or NSEFetcher()
    column = {"sast": "timestamp", "shareholding_filings": "broadcastDate"}[name]
    n, day = 0, start
    while day <= end:
        last = min((day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1), end)
        # ask for the whole range with the same URL the daily run uses
        url = re.sub(r"from_date=[\d-]+", f"from_date={day:%d-%m-%Y}", source.url(last))
        raw = fetcher.fetch_url(url, name, json_api=True)
        by_day = defaultdict(list)
        for r in _records(raw or b"[]"):
            d = _nse_day(r[column])
            by_day[d + timedelta(days=max(0, 7 - d.isoweekday()) + 1) if d.weekday() >= 5 else d].append(r)
        d = day
        while d <= last:
            if d.weekday() < 5 and cache.get(source, d) is None:
                cache.put(source, d, json.dumps(by_day.get(d, [])).encode())
                n += 1
            d += timedelta(days=1)
        day = last + timedelta(days=1)
    return n


def main() -> int:
    from app.ingest.backfill import run_backfill
    from app.platform.profile import build_platform
    p = argparse.ArgumentParser(prog="python -m app.ingest.disclosures", description=__doc__.split("\n\n")[0])
    p.add_argument("--from", dest="start", required=True, help="YYYY-MM-DD")
    p.add_argument("--to", dest="end", default=None, help="YYYY-MM-DD (default: yesterday)")
    a = p.parse_args()
    logging.basicConfig(level=logging.INFO)
    platform = build_platform()
    start, end = date.fromisoformat(a.start), date.fromisoformat(a.end) if a.end else platform.clock.today_ist() - timedelta(days=1)
    for name in ("sast", "shareholding_filings"):
        prefill(platform, name, start, end)
    print(run_backfill(platform, start, end, sources=["sast", "shareholding_filings"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
