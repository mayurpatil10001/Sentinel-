"""
Backtest the OI-concentration and option-pinning detectors on past expiries from Upstox's expired-instrument history.

    python -m tools.upstox_expiry_backtest [--underlyings NIFTY BANKNIFTY] [--strikes 15] [--days 5] [--out FILE]

Needs UPSTOX_ANALYTICS_TOKEN (and the Upstox Plus plan for expired instruments). Read-only GETs. For each listed
expiry it rebuilds the end-of-day chain (strikes around the futures close) for the last N trading days before
expiry from daily candles with open interest, runs both detectors on each day, and writes one JSON line per
(underlying, expiry, day). It first prints what is available: expiries per underlying and the earliest one.
Detector thresholds are not touched; results are for reading, never alerts.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

UNDERLYINGS = {"NIFTY": "NSE_INDEX|Nifty 50", "BANKNIFTY": "NSE_INDEX|Nifty Bank", "FINNIFTY": "NSE_INDEX|Nifty Fin Service"}


def chain_days(up, und_key: str, expiry: str, strikes: int, days: int) -> dict:
    """{day: DataFrame(strike, expiry, option_type, oi, ltp, underlying_value)} for the last `days` days to expiry."""
    exp = date.fromisoformat(expiry)
    start = (exp - timedelta(days=days * 2 + 6)).isoformat()
    futs = up.expired_contracts(und_key, expiry, "future")
    if not futs:
        return {}
    fut = {datetime.fromtimestamp(c["timestamp"]).date(): c["close"]
           for c in up.expired_candles(futs[0]["instrument_key"], "day", start, expiry)}
    if not fut:
        return {}
    last_close = fut[max(fut)]
    opts = sorted(up.expired_contracts(und_key, expiry, "option"), key=lambda c: abs(c["strike_price"] - last_close))
    rows = []
    for c in opts[: strikes * 4]:                          # CE + PE, ±strikes around the last futures close
        for k in up.expired_candles(c["instrument_key"], "day", start, expiry):
            rows.append({"day": datetime.fromtimestamp(k["timestamp"]).date(), "strike": float(c["strike_price"]),
                         "expiry": exp, "option_type": c["instrument_type"], "oi": k.get("oi"), "ltp": k["close"]})
    if not rows:
        return {}
    df = pd.DataFrame(rows)
    out = {}
    for d in sorted(df["day"].unique())[-days:]:
        part = df[df["day"] == d].drop(columns="day").copy()
        part["underlying_value"] = fut.get(d, last_close)     # futures close stands in for spot (shortcut: no index EOD here)
        out[d] = part
    return out


def main() -> int:
    from app.detection.oi_manipulation import detect_oi_concentration
    from app.detection.option_pinning import detect_option_pinning
    from data.ingest.market_data import get_upstox_adapter

    ap = argparse.ArgumentParser()
    ap.add_argument("--underlyings", nargs="*", default=list(UNDERLYINGS))
    ap.add_argument("--strikes", type=int, default=15)
    ap.add_argument("--days", type=int, default=5)
    ap.add_argument("--out", default="var/upstox_expiry_backtest.jsonl")
    a = ap.parse_args()
    from data.ingest.upstox import UpstoxPlanError
    up = get_upstox_adapter()
    try:
        avail = {u: up.expired_expiries(UNDERLYINGS[u]) for u in a.underlyings}
    except UpstoxPlanError as e:                       # Upstox's refusal is reported, never worked around
        print(f"No expired-instrument history available: {e}")
        return 1
    for u, es in avail.items():
        print(f"{u}: {len(es)} expiries" + (f", {min(es)} to {max(es)}" if es else ""))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        for u, es in avail.items():
            for e in sorted(es):
                for d, df in chain_days(up, UNDERLYINGS[u], e, a.strikes, a.days).items():
                    t = datetime.combine(d, datetime.min.time()).replace(hour=15, minute=30)
                    oi = detect_oi_concentration(df, u, "NSE", t)
                    pin = detect_option_pinning(df, u, "NSE", float(df["underlying_value"].iloc[0]), df["expiry"].iloc[0], t)
                    f.write(json.dumps({"underlying": u, "expiry": e, "day": d.isoformat(), "oi_signals": len(oi),
                                        "pinning": bool(pin), "strikes": int(df["strike"].nunique())}) + "\n")
                    print(u, e, d, "OI", len(oi), "pin", bool(pin), flush=True)
    print("written", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
