# Upstox as a second market-data provider (2026-12-05)

## What is wired

- `data/ingest/market_data.py`: the `MarketDataProvider` interface (quotes, daily and intraday candles, option
  chain, futures quote, instrument master, connection status) and the router. Fyers (`data/ingest/fyers_stream.py`)
  implements it unchanged. Upstox (`data/ingest/upstox.py`) returns the same shapes, keyed by Fyers symbols, so the
  detectors don't change.
- Routing per data type is in `config/market_data.yaml`:
  - Quotes and option chain try Fyers first, then Upstox.
  - Daily and intraday candles try Upstox first (no daily login), then Fyers.
  - Expired instruments and the instrument master come from Upstox only.

  **Settings → "Market data from" (Fyers or Upstox)** overrides that order: the chosen provider goes first for
  quotes, option chain, daily and intraday candles, and the other one is only the fallback. Upstox-only types
  (expired, instruments) stay on Upstox. Upstox uses the same `UPSTOX_ANALYTICS_TOKEN` from `.env`; nothing new is
  stored. The choice applies at once (no restart), including the Watchlist's live quotes, which then come from
  Upstox with no Fyers login.

  When a call fails, or its circuit breaker is open, the router tries the next provider. Each scan stores which
  provider served what, and any fallbacks, in `scan_runs.providers`.
- Cross-check: each scan compares the LTP of 5 symbols across both providers. A difference over 0.5% sets
  `scan_runs.data_quality` to `degraded`, and `data_quality_detail` names the symbols.
- Each provider has its own limits:
  - Fyers keeps its own circuit breaker and rate-limit retries.
  - Upstox has its own circuit breaker (5 failures, 30 s), plus a limiter at 50 per second, 500 per minute and
    2,000 per 30 minutes.

  Sources shows both providers, with last success and failures.
- Token: `UPSTOX_ANALYTICS_TOKEN` in `.env`, or `%APPDATA%\Nirikshak\.env` for the .exe.
  - The token is never logged or shown, and it is masked (`***`) in every error text.
  - Expiry comes from the token's JWT `exp` claim if it has one. Otherwise set
    `UPSTOX_ANALYTICS_TOKEN_EXPIRES=YYYY-MM-DD`; Upstox gives 1 year from when the token is generated.
  - Sources warns from 30 days before expiry.
- Read-only: every Upstox call goes through one `requests.get`. `tests/test_upstox_provider.py` fails if any other
  HTTP method appears in the module.
- With no Upstox token, the router serves Fyers alone, as before. When the Fyers login has lapsed but an Upstox
  token is set, scheduled scans run on Upstox instead of being skipped.
- Limits of this version:
  - Live alerts are labelled by the provider that actually served the data: `live_fyers` or `live_upstox`. For
    watchlist detectors that is the provider of the daily candles; for OI, pinning and IV that is the provider of
    the option chain; for basis that is the provider of the quotes. EOD scans keep `eod_history`.
  - The Upstox Python SDK is listed in `requirements-brokers.txt` as asked, but the adapter doesn't use it. Plain
    GETs keep the read-only guarantee checkable in a single function.
- The test responses in `tests/fixtures/upstox/` are shaped after Upstox's documentation examples. They are not
  live recordings at first. Since 2026-12-06 they are real responses recorded with `python -m tools.upstox_record`:
  - quotes for RELIANCE, SBIN and INFY;
  - RELIANCE daily candles;
  - the NIFTY chain;
  - the Plus-plan refusal;
  - an invalid-token reply.

  See `tests/fixtures/upstox/README.md`. None of the files contains the token, and a test fixture keeps the real
  token out of every test.
- Found in the recordings: after the close the order book is one-sided (bid 0, ask = close), so the spread now
  counts only when both sides exist (it came out as 100 %). Outside the auction the closing-auction fields are 0,
  and nothing is stored then.

## Closing auction (CAS)

NSE's closing auction for F&O stocks started on 3 Aug 2026: an order window from about 15:20 to 15:28–15:30 IST, with
the close set by the auction.

Upstox's full-quote endpoint (`/v3/market-quote/quotes`) carries these fields:
- `indicative_equilibrium_price`
- `indicative_equilibrium_quantity`
- `indicative_imbalance_quantity_total`
- `indicative_imbalance_quantity_market`
- `reference_price`
- `cas_eligible`

Upstox's docs don't say when these fields are filled. They also don't publish the final auction price as a separate
field, and they offer no history of CAS data.

**Stored:** scans that run between 15:15 and 15:40 IST, with an Upstox token, write those values for each scanned
stock to `closing_auction_snapshots` (one row per stock per scan, with LTP and previous close).

## Basis check at the same moment (designed, NOT enabled)

**Why the end-of-day rule was removed.** Since 3 Aug, the cash close of an F&O stock is the auction price at about
15:30. Futures trade on to 15:40, and their close is a different measurement. Comparing the two end-of-day closes
compares prices from different times: on 30 Nov, 107 of 218 F&O stocks crossed 0.5% (`docs/ALERT_AUDIT_2026-12-04.md`).

**Design:**
- **Inputs:** for each CAS-eligible stock, one Upstox full-quote call taken during the auction (15:21–15:27 IST) for
  the cash key and the near-month futures key in the same request. All values then share one timestamp. Use:
  - the futures LTP and best bid/ask;
  - the cash `indicative_equilibrium_price`, or the cash LTP before 15:15.
- **Fair basis:** fair = cash × (1 + r × days to expiry / 365), less any dividend expected before expiry. Measure the
  distortion as (futures − fair) / cash.
- **Signal:** a stock is far out of line with its own recent snapshots taken at the same time of day. This needs
  about 20 stored snapshot days before scoring starts; no fixed 0.5% limit.
- **Exclusions:**
  - days with a corporate action or index rebalance on the stock;
  - stocks whose `indicative_imbalance_quantity_total` is large compared with the equilibrium quantity (the
    indicative price is still moving);
  - futures with a bid–ask spread above the distortion.
- **Switch:** `basis_same_moment: false` (not added to any config until it is designed in code and tested).

**Does this make the removed end-of-day rule valid again? No.** The end-of-day rule uses bhavcopy closes, and those
still come from different times and methods. A same-moment check is a different, intraday measurement:
- It can only start once CAS snapshots have been collected for some weeks.
- It can't be backtested: Upstox offers no CAS history, and the expired-instrument candles are minute or day bars,
  not auction values.

The existing live index-futures basis check, which compares Fyers quotes taken in one call, already works on the
same-moment principle.

## Expired instruments (OI and pinning backtest)

**What Upstox documents** (Upstox Plus plan only; error UDAPI1149 without it):
- The expiry list for an underlying covers "up to six months" of past expiries.
- Expired option and futures contracts can be listed per expiry.
- Expired candles come as 1, 3, 5, 15 and 30 minute bars or day bars (the page also lists week and month), and they
  include open interest.
- No earliest date is stated anywhere in the docs.

For comparison, the standard historical candles go back to January 2000 for day bars and January 2022 for minute
bars. They cover live instruments only.

**Measured 2026-12-06 with the real token: none is available to this account.** Upstox refuses every
expired-instrument call with HTTP 401 UDAPI1149: "This API is available exclusively with an Upstox Plus plan
subscription". The token's own claims say `isPlusPlan: false`. The refusal is reported and never worked around: the
tool prints it and stops, and the adapter does not count it as a failure or trip the circuit breaker. So the OI and
pinning backtest on past expiries can't run without a Plus subscription. With Plus, the docs promise about six
months of expiries.

**Tool:** `python -m tools.upstox_expiry_backtest` does the following:
- prints the expiries available per underlying, with the earliest and latest;
- rebuilds the end-of-day chain for the last 5 days before each expiry (±15 strikes around the futures close),
  using the futures close in place of spot;
- runs `detect_oi_concentration` and `detect_option_pinning` without changing thresholds;
- writes `var/upstox_expiry_backtest.jsonl`.

With about six months of expiries, that is roughly 26 weekly NIFTY expiries and 6 monthly ones each for BANKNIFTY and
FINNIFTY. Real pinning labels would still have to come from analysts; the tool only counts signals.
