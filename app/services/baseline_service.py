"""
Instrument 30-day baselines from the backfilled public CM data (refreshed after every daily cycle and at app
start when any are missing):

  avg_daily_volume_30d     mean daily traded quantity over the last 30 stored trading days (CM bhavcopy)
  avg_daily_turnover_30d   mean daily traded value (₹)
  avg_order_size_30d       traded quantity / number of executed trades (TtlNbOfTxsExctd in the cached raw
                           UDiFF file; TOTALTRADES in the legacy format) — the average TRADE size, the closest
                           public proxy for order size

Instruments with no CM rows (indices, F&O-only) keep their values (None stays None, never 0).
"""
from __future__ import annotations

import io
import logging
import zipfile
from datetime import date
from typing import Optional

import pandas as pd

from app.db.models import Instrument
from app.ingest.holidays import special_sessions

logger = logging.getLogger(__name__)
WINDOW = 30
_TRADES = ("TTLNBOFTXSEXCTD", "TOTALTRADES")
_SYMBOL = ("TCKRSYMB", "SYMBOL")


def _trades(raw_path) -> Optional[pd.Series]:
    """Executed trades per symbol from a cached raw bhavcopy zip, or None."""
    try:
        with zipfile.ZipFile(raw_path) as z, z.open(z.namelist()[0]) as f:
            df = pd.read_csv(io.TextIOWrapper(f, encoding="utf-8"))
    except Exception:
        return None
    df.columns = [str(c).strip().upper() for c in df.columns]
    t = next((c for c in _TRADES if c in df.columns), None)
    s = next((c for c in _SYMBOL if c in df.columns), None)
    if t is None or s is None:
        return None
    return pd.to_numeric(df[t], errors="coerce").groupby(df[s].astype(str).str.strip()).sum()


def compute(platform, as_of: Optional[date] = None) -> pd.DataFrame:
    ms = platform.market_store
    special = special_sessions()
    days = [d for d in ms.dates("cm_bhavcopy") if (as_of is None or d <= as_of) and d not in special][-WINDOW:]
    if not days:
        return pd.DataFrame(columns=["volume", "turnover", "order_size"])
    vol, turn, trades = [], [], []
    raw_dir = platform.data_dir / "raw" / "cm_bhavcopy"
    for d in days:
        df = ms.read("cm_bhavcopy", d, d, columns=["symbol", "volume", "turnover"])
        g = df.groupby("symbol")[["volume", "turnover"]].sum()
        vol.append(g["volume"].rename(d))
        turn.append(g["turnover"].rename(d))
        raw = next(iter(raw_dir.glob(f"{d.isoformat()}.*")), None) if raw_dir.is_dir() else None
        tr = _trades(raw) if raw else None
        if tr is not None:
            trades.append(tr.rename(d))
    V, T = pd.concat(vol, axis=1), pd.concat(turn, axis=1)
    out = pd.DataFrame({"volume": V.mean(axis=1), "turnover": T.mean(axis=1)})
    if trades:
        N = pd.concat(trades, axis=1).reindex(columns=V.columns)
        both = V.notna() & N.notna() & (N > 0)
        out["order_size"] = V.where(both).sum(axis=1) / N.where(both).sum(axis=1)
    else:
        out["order_size"] = float("nan")
    return out


def refresh(db, platform, as_of: Optional[date] = None) -> dict:
    insts = db.query(Instrument).filter(Instrument.exchange == "NSE").all()
    if not insts:                       # nothing to fill: don't read 30 days of market data
        return {"instruments_updated": 0, "symbols_with_data": 0}
    base = compute(platform, as_of)
    n = 0
    for inst in insts:
        if inst.symbol not in base.index:
            continue
        r = base.loc[inst.symbol]
        for col, key in (("avg_daily_volume_30d", "volume"), ("avg_daily_turnover_30d", "turnover"),
                         ("avg_order_size_30d", "order_size")):
            v = r[key]
            if pd.notna(v):
                setattr(inst, col, float(v))
        n += 1
    db.commit()
    return {"instruments_updated": n, "symbols_with_data": int(len(base))}


def refresh_if_missing(db, platform) -> Optional[dict]:
    missing = db.query(Instrument).filter(Instrument.exchange == "NSE",
                                          (Instrument.avg_daily_volume_30d.is_(None))
                                          | (Instrument.avg_order_size_30d.is_(None))).count()
    return refresh(db, platform) if missing else None


def after_cycle(platform, day: date) -> dict:
    try:
        from app.db.session import SessionLocal
        db = SessionLocal()
        try:
            return refresh(db, platform, day)
        finally:
            db.close()
    except Exception as e:
        logger.warning("Instrument baselines not refreshed for %s: %s", day, e)
        return {"error": str(e)}
