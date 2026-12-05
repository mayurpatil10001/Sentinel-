Real Upstox responses for tests/test_upstox_provider.py, recorded on 2026-12-06 (a Sunday, so the quotes are the
4 Dec close) with `python -m tools.upstox_record` and read-only GETs. None of the files contains the token.

- quotes.json         /v3/market-quote/quotes for RELIANCE, SBIN, INFY (closing-auction fields are 0 outside the auction)
- candles.json        /v3/historical-candle RELIANCE, days/1, 26 Nov – 6 Dec 2026 (newest first, as sent)
- option_chain.json   /v2/option/chain NIFTY, expiry 2026-12-08 (134 strikes)
- error_plus_only.json  /v2/expired-instruments/expiries: HTTP 401 UDAPI1149, the account has no Upstox Plus plan
- error_401.json      /v3/market-quote/quotes with a dummy (invalid) token: HTTP 401 UDAPI100050
- NSE.json.gz         the instrument-master rows for those stocks and NIFTY's futures and options (2,101 of the full file)
