"""
Public NSE sources (data tier T1): where each comes from, how its raw file
is parsed into a DataFrame, and what the L0 gate checks on it.

URL templates live in config/nse_sources.yaml. Parsers take the raw bytes of
one file and return (frame, content_day). content_day is the trading day the
data is for: the requested day for dated sources, read from the file for
"current" sources (bulk.csv, ASM list, ...). Frames never contain a `date`
column; the MarketStore partition supplies it.
"""
from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable, Optional

import pandas as pd

from data.ingest.nse_bhavcopy import _fill, _parse_bhavcopy_csv, _sources, is_udiff_date


def _csv(raw: bytes) -> pd.DataFrame:
    df = pd.read_csv(io.BytesIO(raw), skipinitialspace=True, dtype=str, keep_default_na=False)
    df.columns = [str(c).strip() for c in df.columns]
    return df


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.strip().replace({"-": None, "": None}), errors="coerce")


def _nse_day(s: str) -> date:
    """'27-NOV-2026', '27-Nov-2026' or '27-Nov-2026 08:09:02' → date."""
    return datetime.strptime(s.strip()[:11].title(), "%d-%b-%Y").date()


class StaleFile(ValueError):
    """The file holds another trading day than the one it was fetched for."""


def _expect_day(values, day: date, what: str, parse=_nse_day) -> None:
    found = {parse(str(v)) for v in set(values)}
    if found and found != {day}:
        raise StaleFile(f"{what}: file is for {', '.join(d.isoformat() for d in sorted(found))}, expected {day}")


def _only_day(days: set, what: str) -> date:
    if len(days) != 1:
        raise ValueError(f"{what}: expected one trading day in the file, found {sorted(days)}")
    return next(iter(days))


# ── parsers ───────────────────────────────────────────────────────────────────

def parse_cm(raw: bytes, day: date):
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        head = pd.read_csv(zf.open(zf.namelist()[0]), dtype=str, usecols=lambda c: c.strip().upper() in ("TRADDT", "TIMESTAMP"))
    for c in head.columns:                        # UDiFF: 2026-12-03; legacy: 05-JUL-2024
        _expect_day(head[c].dropna(), day, "CM bhavcopy",
                    (lambda v: date.fromisoformat(v.strip()[:10])) if c.strip().upper() == "TRADDT" else _nse_day)
    df = _parse_bhavcopy_csv(raw, day).drop(columns=["date", "exchange"])
    return df, day


def parse_fo(raw: bytes, day: date):
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        df = _csv(zf.read(zf.namelist()[0]))
    if "TradDt" in df:
        _expect_day(df["TradDt"], day, "F&O bhavcopy", lambda v: date.fromisoformat(v.strip()[:10]))
    out = pd.DataFrame({
        "instrument": df["FinInstrmTp"].str.strip(),     # IDF/STF futures, IDO/STO options
        "symbol": df["TckrSymb"].str.strip(),
        "expiry": df["XpryDt"].str.strip(),
        "strike": _num(df["StrkPric"]),
        "option_type": df["OptnTp"].str.strip(),
        "open": _num(df["OpnPric"]), "high": _num(df["HghPric"]), "low": _num(df["LwPric"]),
        "close": _num(df["ClsPric"]), "settle": _num(df["SttlmPric"]),
        "underlying": _num(df["UndrlygPric"]),
        "oi": _num(df["OpnIntrst"]), "oi_change": _num(df["ChngInOpnIntrst"]),
        "volume": _num(df["TtlTradgVol"]), "turnover": _num(df["TtlTrfVal"]),
        "lot_size": _num(df["NewBrdLotQty"]),
    })
    return out, day


def parse_delivery(raw: bytes, day: date):
    df = _csv(raw)
    if "DATE1" in df:
        _expect_day(df["DATE1"], day, "delivery file")
    out = pd.DataFrame({
        "symbol": df["SYMBOL"].str.strip(), "series": df["SERIES"].str.strip(),
        "close": _num(df["CLOSE_PRICE"]), "avg_price": _num(df["AVG_PRICE"]),
        "volume": _num(df["TTL_TRD_QNTY"]), "turnover_lacs": _num(df["TURNOVER_LACS"]),
        "trades": _num(df["NO_OF_TRADES"]),
        "delivery_qty": _num(df["DELIV_QTY"]), "delivery_pct": _num(df["DELIV_PER"]),  # "-" → NaN
    })
    return out, day


def _parse_deals(raw: bytes, day: date, what: str):
    df = _csv(raw)
    if df.empty:
        return pd.DataFrame(columns=["symbol", "security_name", "client_name", "side", "quantity", "price"]), None
    price_col = next(c for c in df.columns if c.startswith("Trade Price"))
    out = pd.DataFrame({
        "symbol": df["Symbol"].str.strip(), "security_name": df["Security Name"].str.strip(),
        "client_name": df["Client Name"].str.strip(), "side": df["Buy/Sell"].str.strip().str.upper(),
        "quantity": _num(df["Quantity Traded"]), "price": _num(df[price_col]),
    })
    return out, _only_day({_nse_day(d) for d in df["Date"]}, what)


def parse_bulk(raw: bytes, day: date):
    return _parse_deals(raw, day, "bulk deals")


def parse_block(raw: bytes, day: date):
    return _parse_deals(raw, day, "block deals")


def parse_bands(raw: bytes, day: date):
    df = _csv(raw)
    out = pd.DataFrame({
        "symbol": df["Symbol"].str.strip(), "series": df["Series"].str.strip(),
        "band_from": df["From"].str.strip(), "band_to": df["To"].str.strip(),   # "No Band" stays text
        "band_from_pct": _num(df["From"]), "band_to_pct": _num(df["To"]),
    })
    return out, day


def parse_asm(raw: bytes, day: date):
    doc = json.loads(raw)
    rows = []
    for key, label in (("longterm", "LTASM"), ("shortterm", "STASM")):
        for r in (doc.get(key) or {}).get("data") or []:
            rows.append({"symbol": r["symbol"], "isin": r.get("isin"), "list": label,
                         "stage": r.get("asmSurvIndicator"), "surv_code": r.get("survCode"),
                         "_day": _nse_day(r["asmTime"])})
    df = pd.DataFrame(rows, columns=["symbol", "isin", "list", "stage", "surv_code", "_day"])
    # NSE repeats some entries differing only in company-name case (seen 2026-11-27): exact
    # duplicates carry no information. Conflicting duplicates still fail the gate.
    return (df.drop(columns="_day").drop_duplicates().reset_index(drop=True),
            _only_day(set(df["_day"]), "ASM list") if rows else None)


def parse_gsm(raw: bytes, day: date):
    rows = [{"symbol": r["symbol"], "isin": r.get("isin"), "stage": r.get("gsmStage"),
             "surv_code": r.get("survCode"), "_day": _nse_day(r["gsmTime"])} for r in json.loads(raw)]
    df = pd.DataFrame(rows, columns=["symbol", "isin", "stage", "surv_code", "_day"])
    return (df.drop(columns="_day").drop_duplicates().reset_index(drop=True),
            _only_day(set(df["_day"]), "GSM list") if rows else None)


def parse_announcements(raw: bytes, day: date):
    rows = [{"symbol": r.get("symbol"), "isin": r.get("sm_isin"), "company": r.get("sm_name"),
             "category": r.get("desc"), "announced_at": r.get("an_dt"), "text": r.get("attchmntText"),
             "attachment_url": r.get("attchmntFile")} for r in json.loads(raw)]
    return pd.DataFrame(rows, columns=["symbol", "isin", "company", "category", "announced_at", "text",
                                       "attachment_url"]), day


def _records(raw: bytes) -> list:
    doc = json.loads(raw)
    return doc if isinstance(doc, list) else doc.get("data") or []


def parse_shareholding_filings(raw: bytes, day: date):
    """Shareholding-pattern filings broadcast on `day` (one row each, with the link to the filing's XBRL file)."""
    df = pd.DataFrame([{"symbol": r["symbol"], "isin": r.get("isin"), "quarter_end": _nse_day(r["date"]).isoformat(),
                        "promoter_pct": r.get("pr_and_prgrp"), "public_pct": r.get("public_val"),
                        "record_id": str(r["recordId"]), "xbrl_url": r.get("xbrl") or ""} for r in _records(raw)],
                      columns=["symbol", "isin", "quarter_end", "promoter_pct", "public_pct", "record_id", "xbrl_url"])
    for c in ("promoter_pct", "public_pct"):
        df[c] = _num(df[c])
    return df.drop_duplicates("record_id").reset_index(drop=True), day


def parse_sast(raw: bytes, day: date):
    """SAST Regulation 29 disclosures (large acquisitions and sales) broadcast on `day`."""
    cols = {"symbol": "symbol", "acquirer_name": "acquirerName", "promoter": "promoterType", "side": "acqSaleType",
            "shares_acquired": "noOfShareAcq", "shares_sold": "noOfShareSale", "pct_after": "totAftShare",
            "source_url": "attachement"}
    df = pd.DataFrame([{k: r.get(v) for k, v in cols.items()} for r in _records(raw)], columns=list(cols))
    df["promoter"] = df["promoter"] == "Y"
    for c in ("shares_acquired", "shares_sold", "pct_after"):
        df[c] = _num(df[c])
    return df[df["symbol"].notna() & df["acquirer_name"].notna()].reset_index(drop=True), day


# ── registry ──────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Source:
    name: str                     # also the MarketStore dataset name
    history: str                  # "dated" | "current"
    ext: str                      # raw-cache file extension
    parse: Callable[[bytes, date], tuple]
    key: tuple                    # duplicate-key check
    prices: tuple = ()            # must be > 0 where present
    full_market: bool = False     # lists the whole market daily → row-count check
    description: str = ""
    min_day: Optional[date] = None
    json_api: bool = False        # www.nseindia.com/api/... (needs the session cookie)
    extra: dict = field(default_factory=dict)

    def url(self, day: date) -> str:
        if self.name == "cm_bhavcopy":
            from data.ingest.nse_bhavcopy import _bhavcopy_url
            return _bhavcopy_url(day)
        # Filings sent at the weekend are read on Monday.
        # shortcut: filings sent on a midweek exchange holiday are missed; use the last trading day if that matters
        since = day - timedelta(days=2) if day.weekday() == 0 else day
        return _fill(_sources()["ingest"][self.name]["url"].replace("{since}", f"{since:%d-%m-%Y}"), day)

    def available_on(self, day: date) -> bool:
        return self.min_day is None or day >= self.min_day


def _cfg(name: str) -> dict:
    return _sources()["ingest"][name]


SOURCES: dict[str, Source] = {s.name: s for s in [
    Source("cm_bhavcopy", "dated", "zip", parse_cm, ("symbol", "series"), ("open", "high", "low", "close"),
           full_market=True, description="NSE CM bhavcopy, EQ series (legacy to 2024-07-05, UDiFF after)"),
    Source("fo_bhavcopy", "dated", "zip", parse_fo, ("instrument", "symbol", "expiry", "strike", "option_type"),
           ("settle",), full_market=True, description="NSE F&O bhavcopy (UDiFF)",
           min_day=_cfg("fo_bhavcopy")["from"]),
    Source("delivery", "dated", "csv", parse_delivery, ("symbol", "series"), ("close",), full_market=True,
           description="Security-wise delivery % (sec_bhavdata_full)"),
    Source("bulk_deals", "current", "csv", parse_bulk, ("symbol", "client_name", "side", "quantity", "price"),
           ("price",), description="Bulk deals (latest day only; no historical file)"),
    Source("block_deals", "current", "csv", parse_block, ("symbol", "client_name", "side", "quantity", "price"),
           ("price",), description="Block deals (latest day only; no historical file)"),
    Source("price_bands", "dated", "csv", parse_bands, ("symbol", "series"), description="Price-band changes"),
    Source("asm", "current", "json", parse_asm, ("symbol", "isin", "list"), json_api=True,
           description="ASM surveillance list (current list only)"),
    Source("gsm", "current", "json", parse_gsm, ("symbol", "isin"), json_api=True,
           description="GSM surveillance list (current list only)"),
    Source("announcements", "dated", "json", parse_announcements, (), json_api=True,
           description="Corporate announcements"),
    Source("shareholding_filings", "dated", "json", parse_shareholding_filings, ("record_id",), json_api=True,
           description="Quarterly shareholding patterns (promoter %, named holders from each filing)"),
    Source("sast", "dated", "json", parse_sast, (), json_api=True,
           description="SAST Regulation 29: large acquisitions and sales"),
]}

# Asked once and not available. Shown in the Sources view; a refusal is never worked around.
UNAVAILABLE = {
    "bulk_deals_history": "NSE's historical bulk/block-deal API answers HTTP 503, so deals build up from the daily files",
    "bse_bulk_deals": "BSE has no plain file for its bulk-deal archive (a JavaScript page only)",
    "promoter_pledges": "NSE's pledge API returns no rows without a browser session, which its homepage refuses (HTTP 403)",
    "insider_trades": "NSE's insider-trading (PIT) API returns no rows without a browser session, which its homepage "
                      "refuses (HTTP 403)",
}

# Days on which these must all pass the gate before the day can teach a model.
LEARNING_SOURCES = ("cm_bhavcopy", "delivery")
