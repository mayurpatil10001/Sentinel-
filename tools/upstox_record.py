"""
Record real Upstox responses for the tests (read-only GETs; needs UPSTOX_ANALYTICS_TOKEN).

    python -m tools.upstox_record [--symbols RELIANCE SBIN INFY] [--out tests/fixtures/upstox/recorded]

Writes quotes.json, candles.json, option_chain.json, expired_expiries.json and NSE.json.gz (only the rows the
tests need) as the API returned them. Responses carry no token; the files are checked for it before writing.
"""
from __future__ import annotations

import argparse
import gzip
import json
from datetime import date, timedelta
from pathlib import Path


def main(argv=None) -> int:
    from data.ingest import upstox
    from data.ingest.market_data import get_upstox_adapter

    ap = argparse.ArgumentParser()
    ap.add_argument("--symbols", nargs="*", default=["RELIANCE", "SBIN", "INFY"])
    ap.add_argument("--out", default="tests/fixtures/upstox")
    a = ap.parse_args(argv)
    tok = upstox.token()
    if not tok:
        raise SystemExit(f"{upstox.TOKEN_ENV} is not set")
    up = get_upstox_adapter()
    raw = {}
    original = up._http

    def keep(url, headers, params, timeout):                 # the adapter's own GET, with the body kept
        r = original(url, headers, params, timeout)
        if url != upstox.MASTER_URL:
            raw[url.split(upstox.BASE, 1)[-1].split("/")[2]] = r.json()
        return r

    up._http = keep
    fsyms = [f"NSE:{s}-EQ" for s in a.symbols]
    up.get_quotes_normalized(fsyms)
    quotes = raw.pop("market-quote")
    to = date.today()
    up.get_history(fsyms[0], from_date=(to - timedelta(days=10)).isoformat(), to_date=to.isoformat())
    candles = raw.pop("historical-candle")
    up.get_option_chain("NSE:NIFTY50-INDEX", strike_count=3)
    chain = raw.pop("option")
    try:
        up.expired_expiries("NSE_INDEX|Nifty 50")
    except upstox.UpstoxPlanError:                              # Upstox Plus only: the refusal itself is recorded
        pass
    expiries = raw.pop("expired-instruments")
    keys = {up.instrument_key(s) for s in fsyms} | {"NSE_INDEX|Nifty 50"}
    master = [r for r in up.instrument_master() if r.get("instrument_key") in keys
              or (r.get("underlying_key") == "NSE_INDEX|Nifty 50" and r.get("instrument_type") in ("FUT", "CE", "PE"))]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    files = {"quotes.json": quotes, "candles.json": candles, "option_chain.json": chain,
             ("expired_expiries.json" if expiries.get("status") == "success" else "error_plus_only.json"): expiries}
    for name, body in files.items():
        text = json.dumps(body, indent=1)
        assert tok not in text, "token found in a response; nothing written"
        (out / name).write_text(text, encoding="utf-8")
    (out / "NSE.json.gz").write_bytes(gzip.compress(json.dumps(master).encode()))
    print(f"recorded {', '.join(files)} and {len(master)} master rows for {', '.join(a.symbols)} to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
