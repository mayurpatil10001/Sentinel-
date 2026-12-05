"""
Upstox market data (read-only), the second provider beside Fyers (data/ingest/market_data.py routes between them).

Auth: the Analytics Token (UPSTOX_ANALYTICS_TOKEN in .env, or %APPDATA%/Nirikshak/.env for the .exe). Upstox says
it is valid for one year and supports only GET market-data calls; this module makes GET calls only (one function,
`_get`; tests/test_upstox_provider.py fails on any other HTTP method). The token is never logged, never shown and is
masked in every error text.

Output is in the same shapes the Fyers adapter returns (normalised quotes, candle dicts, the option-chain "raw" the
detectors parse), keyed by Fyers symbols, so detection code is unchanged whichever provider served the data.

Endpoints (upstox.com/developer/api-documentation, read 2026-12-05):
  quotes        GET /v3/market-quote/quotes?instrument_key=a,b      ≤ 500 keys; closing-auction (CAS) fields
  candles       GET /v3/historical-candle/{key}/{unit}/{interval}/{to}/{from}
  intraday      GET /v3/historical-candle/intraday/{key}/{unit}/{interval}
  option chain  GET /v2/option/chain?instrument_key=&expiry_date=
  expired       GET /v2/expired-instruments/expiries | option/contract | future/contract | historical-candle/...
                (Upstox Plus plan; the expiry list covers about six months)
  master        https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz (refreshed ~06:00 IST)
Limits: 50 / s, 500 / min, 2,000 / 30 min per API.
"""
from __future__ import annotations

import base64
import gzip
import json
import logging
import os
import threading
import time
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from data.ingest.errors import BrokerAuthError, BrokerStreamError, IngestError
from data.ingest.market_data import MarketDataProvider
from data.ingest.resilience import CircuitBreaker

logger = logging.getLogger(__name__)

try:                                        # scripts and tools: the repo's .env (the desktop also loads %APPDATA%)
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
except ImportError:
    pass

BASE = "https://api.upstox.com"
MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
TOKEN_ENV, EXPIRY_ENV = "UPSTOX_ANALYTICS_TOKEN", "UPSTOX_ANALYTICS_TOKEN_EXPIRES"
WARN_DAYS = 30
INDEX_KEYS = {"NIFTY50-INDEX": "NSE_INDEX|Nifty 50", "NIFTYBANK-INDEX": "NSE_INDEX|Nifty Bank",
              "FINNIFTY-INDEX": "NSE_INDEX|Nifty Fin Service"}
CAS_FIELDS = ("indicative_equilibrium_price", "indicative_equilibrium_quantity", "indicative_imbalance_quantity_total",
              "indicative_imbalance_quantity_market", "reference_price", "cas_eligible")
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


class UpstoxAuthError(BrokerAuthError):
    """Token missing, invalid or expired. (BrokerAuthError's own text names Kite; this one says Upstox.)"""

    def __init__(self, message: str = ""):
        IngestError.__init__(self, message)


class UpstoxError(BrokerStreamError):
    def __init__(self, message: str = ""):
        IngestError.__init__(self, message)


class UpstoxPlanError(UpstoxError):
    """Upstox refused because the endpoint needs the Upstox Plus plan (UDAPI1149): not retried, not a failure."""


PLUS_ONLY = "UDAPI1149"


def token() -> str:
    return os.environ.get(TOKEN_ENV, "").strip()


def mask(text: str, secret: Optional[str] = None) -> str:
    secret = token() if secret is None else secret
    return text.replace(secret, "***") if secret else text


def token_expiry(tok: Optional[str] = None) -> Optional[date]:
    """The JWT `exp` claim if the token carries one, else UPSTOX_ANALYTICS_TOKEN_EXPIRES (YYYY-MM-DD), else None."""
    tok = token() if tok is None else tok
    parts = tok.split(".")
    if len(parts) == 3:
        try:
            claims = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
            if claims.get("exp"):
                return datetime.utcfromtimestamp(int(claims["exp"])).date()
        except (ValueError, TypeError):
            pass
    raw = os.environ.get(EXPIRY_ENV, "").strip()
    try:
        return date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


class RateLimiter:
    """Sliding windows (50 / s, 500 / min, 2,000 / 30 min): waits instead of letting Upstox answer 429."""

    def __init__(self, limits=((50, 1.0), (500, 60.0), (2000, 1800.0)), clock=time.monotonic, sleep=time.sleep):
        self.limits, self.clock, self.sleep = limits, clock, sleep
        self.calls: deque = deque()
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            while True:
                now = self.clock()
                while self.calls and now - self.calls[0] >= self.limits[-1][1]:
                    self.calls.popleft()
                delay = 0.0
                for n, span in self.limits:
                    recent = [t for t in self.calls if now - t < span]
                    if len(recent) >= n:
                        delay = max(delay, span - (now - recent[-n]))
                if delay <= 0:
                    self.calls.append(now)
                    return
                self.sleep(delay)


def _http_get(url: str, headers: dict, params: Optional[dict], timeout: float):
    import requests                        # lazy: the desktop imports this module without a network stack loaded
    return requests.get(url, headers=headers, params=params, timeout=timeout)


class UpstoxMarketDataAdapter(MarketDataProvider):
    name = "upstox"

    def __init__(self, get=_http_get, data_dir: Optional[Path] = None, limiter: Optional[RateLimiter] = None):
        self._http = get
        self.data_dir = Path(data_dir or os.environ.get("NIRIKSHAK_DATA_DIR") or "var/nirikshak")
        self.limiter = limiter or RateLimiter()
        self._circuit_breaker = CircuitBreaker(source_name="upstox_api", failure_threshold=5, cooldown_seconds=30)
        self.failures_total = 0
        self.last_error: Optional[str] = None
        self._master: Optional[list] = None

    # ── the only HTTP call ────────────────────────────────────────────────────
    def _get(self, path: str, params: Optional[dict] = None) -> Any:
        tok = token()
        if not tok:
            raise UpstoxAuthError(f"Upstox: {TOKEN_ENV} is not set in .env")
        self._circuit_breaker.before_request()
        self.limiter.wait()
        try:
            r = self._http(BASE + path, {"Authorization": f"Bearer {tok}", "Accept": "application/json"}, params, 15)
            body = r.json()
        except Exception as e:
            self._fail(f"Upstox request failed ({path.split('?')[0]}): {e}", tok)
        if PLUS_ONLY in _errors(body):                   # a refusal by plan, the token is fine: never worked around
            self._circuit_breaker.on_success()
            raise UpstoxPlanError(mask(f"Upstox refused ({path.split('?')[0]}): needs the Upstox Plus plan "
                                       f"({_errors(body)})", tok))
        if r.status_code in (401, 403):
            self._circuit_breaker.on_failure()
            raise UpstoxAuthError(mask(f"Upstox refused the token (HTTP {r.status_code}): {_errors(body)}", tok))
        if r.status_code != 200 or body.get("status") != "success":
            self._fail(f"Upstox error (HTTP {r.status_code}, {path.split('?')[0]}): {_errors(body)}", tok)
        self._circuit_breaker.on_success()
        return body.get("data")

    def _fail(self, msg: str, tok: str):
        self._circuit_breaker.on_failure()
        self.failures_total += 1
        self.last_error = mask(msg, tok)
        raise UpstoxError(self.last_error)

    # ── instruments ───────────────────────────────────────────────────────────
    def instrument_master(self) -> list:
        """NSE instrument master, cached for the day under <data_dir>/raw/upstox/ (public file, no token sent)."""
        if self._master is not None:
            return self._master
        f = self.data_dir / "raw" / "upstox" / f"NSE_{date.today().isoformat()}.json.gz"
        if not f.exists():
            r = self._http(MASTER_URL, {"Accept": "application/json"}, None, 60)
            if r.status_code != 200:
                raise UpstoxError(f"Upstox instrument master: HTTP {r.status_code}")
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(r.content)
        self._master = json.loads(gzip.decompress(f.read_bytes()))
        return self._master

    def instrument_key(self, fyers_symbol: str) -> Optional[str]:
        """NSE:RELIANCE-EQ → NSE_EQ|INE002A01018; NSE:NIFTY50-INDEX → NSE_INDEX|Nifty 50; NSE:RELIANCE25DECFUT → NSE_FO|…"""
        sym = fyers_symbol.split(":", 1)[-1]
        if sym in INDEX_KEYS:
            return INDEX_KEYS[sym]
        rows = self.instrument_master()
        if sym.endswith("-EQ") or sym.endswith("-BE"):
            want = sym.rsplit("-", 1)[0]
            return next((r["instrument_key"] for r in rows
                         if r.get("segment") == "NSE_EQ" and r.get("trading_symbol") == want), None)
        if sym.endswith("FUT") and len(sym) > 8 and sym[-6:-3] in MONTHS:
            und, yy, mon = sym[:-8], int(sym[-8:-6]), MONTHS.index(sym[-6:-3]) + 1
            for r in rows:
                if r.get("instrument_type") == "FUT" and r.get("underlying_symbol") == und:
                    e = _expiry(r.get("expiry"))
                    if e and (e.year % 100, e.month) == (yy, mon):
                        return r["instrument_key"]
        return None

    def _keys(self, symbols: List[str]) -> Dict[str, str]:
        out = {}
        for s in symbols:
            k = self.instrument_key(s)
            if k:
                out[k] = s
        return out

    # ── quotes ────────────────────────────────────────────────────────────────
    def get_quotes_normalized(self, symbols: List[str]) -> List[Dict[str, Any]]:
        """Same keys as data.ingest.fyers_stream.normalize_quotes, plus `closing_auction` when Upstox sends CAS fields."""
        keys = self._keys(symbols)
        out = []
        items = list(keys.items())
        for i in range(0, len(items), 500):
            data = self._get("/v3/market-quote/quotes",
                             {"instrument_key": ",".join(k for k, _ in items[i:i + 500])}) or {}
            for q in data.values():
                sym = keys.get(q.get("instrument_token"))
                if sym:
                    out.append(_quote(q, sym))
        return out

    # ── candles ───────────────────────────────────────────────────────────────
    def get_history(self, symbol: str, resolution: str = "D", days: int = 30, from_date: Optional[str] = None,
                    to_date: Optional[str] = None) -> List[Dict[str, Any]]:
        key = self.instrument_key(symbol)
        if not key:
            raise UpstoxError(f"Upstox: no instrument for {symbol}")
        to_date = to_date or date.today().isoformat()
        from_date = from_date or (date.today() - timedelta(days=days)).isoformat()
        unit, n = ("days", 1) if resolution == "D" else ("weeks", 1) if resolution == "W" else \
            ("months", 1) if resolution == "M" else ("minutes", int(resolution))
        data = self._get(f"/v3/historical-candle/{quote(key, safe='')}/{unit}/{n}/{to_date}/{from_date}") or {}
        return _candles(data, symbol)

    def get_intraday(self, symbol: str, minutes: int = 1) -> List[Dict[str, Any]]:
        key = self.instrument_key(symbol)
        if not key:
            raise UpstoxError(f"Upstox: no instrument for {symbol}")
        return _candles(self._get(f"/v3/historical-candle/intraday/{quote(key, safe='')}/minutes/{minutes}") or {}, symbol)

    # ── derivatives ───────────────────────────────────────────────────────────
    def nearest_expiry(self, underlying_key: str, today: Optional[date] = None) -> Optional[date]:
        today = today or date.today()
        es = {_expiry(r.get("expiry")) for r in self.instrument_master()
              if r.get("underlying_key") == underlying_key and r.get("instrument_type") in ("CE", "PE")}
        es = sorted(e for e in es if e and e >= today)
        return es[0] if es else None

    def get_option_chain(self, underlying_symbol: str, strike_count: int = 10) -> Dict[str, Any]:
        """Nearest expiry, ±strike_count strikes around spot, in the nested layout _parse_fyers_chain reads."""
        key = self.instrument_key(underlying_symbol)
        exp = self.nearest_expiry(key) if key else None
        if not exp:
            raise UpstoxError(f"Upstox: no option expiry for {underlying_symbol}")
        data = self._get("/v2/option/chain", {"instrument_key": key, "expiry_date": exp.isoformat()}) or []
        data = sorted(data, key=lambda x: x.get("strike_price", 0))
        spot = next((x.get("underlying_spot_price") for x in data if x.get("underlying_spot_price")), 0) or 0
        atm = min(range(len(data)), key=lambda i: abs(data[i]["strike_price"] - spot)) if data else 0
        rows = []
        for x in data[max(0, atm - strike_count): atm + strike_count + 1]:
            rows.append({"strike_price": x["strike_price"], "expiry": x.get("expiry") or exp.isoformat(),
                         "underlying_value": x.get("underlying_spot_price") or spot,
                         "call_options": _leg(x.get("call_options")), "put_options": _leg(x.get("put_options"))})
        return {"underlying": underlying_symbol, "raw": {"optionChainData": rows},
                "timestamp": datetime.utcnow().isoformat() + "Z"}

    # ── expired instruments (Upstox Plus) ─────────────────────────────────────
    def expired_expiries(self, underlying_key: str) -> List[str]:
        return list(self._get("/v2/expired-instruments/expiries", {"instrument_key": underlying_key}) or [])

    def expired_contracts(self, underlying_key: str, expiry: str, kind: str = "option") -> List[dict]:
        return list(self._get(f"/v2/expired-instruments/{kind}/contract",
                              {"instrument_key": underlying_key, "expiry_date": expiry}) or [])

    def expired_candles(self, expired_key: str, interval: str, from_date: str, to_date: str) -> List[Dict[str, Any]]:
        """interval: 1minute … 30minute or day. Candle rows include open interest (`oi`)."""
        data = self._get(f"/v2/expired-instruments/historical-candle/{quote(expired_key, safe='')}/"
                         f"{interval}/{to_date}/{from_date}") or {}
        return _candles(data, expired_key)

    # ── health ────────────────────────────────────────────────────────────────
    def get_connection_status(self) -> Dict[str, Any]:
        exp = token_expiry()
        left = (exp - date.today()).days if exp else None
        return {"source": "Upstox API", "token_present": bool(token()), "token_expires": exp.isoformat() if exp else None,
                "days_left": left, "expiry_warning": left is not None and left <= WARN_DAYS,
                "circuit_state": self._circuit_breaker.state,
                "circuit_failures": self._circuit_breaker.consecutive_failures,
                "failures_total": self.failures_total, "last_error": self.last_error,
                "last_success_ts": self._circuit_breaker.last_success_ts}


def _errors(body) -> str:
    try:
        errs = body.get("errors") or []
        return "; ".join(f"{e.get('errorCode') or e.get('error_code')}: {e.get('message')}" for e in errs) or str(body)[:200]
    except AttributeError:
        return str(body)[:200]


def _expiry(v) -> Optional[date]:
    if v is None:
        return None
    if isinstance(v, (int, float)):                         # the master file has epoch milliseconds
        return (datetime.utcfromtimestamp(v / 1000) + timedelta(hours=5, minutes=30)).date()
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _quote(q: dict, symbol: str) -> dict:
    ltp = q.get("last_price") or 0
    prev = q.get("prev_close_price") or 0
    ohlc = q.get("ohlc") or {}
    depth = q.get("depth") or {}
    bid = ((depth.get("buy") or [{}])[0] or {}).get("price") or 0
    ask = ((depth.get("sell") or [{}])[0] or {}).get("price") or 0
    out = {"symbol": symbol, "ltp": ltp, "open_price": ohlc.get("open", 0), "high_price": ohlc.get("high", 0),
           "low_price": ohlc.get("low", 0), "close_price": ohlc.get("close", 0), "volume": q.get("volume", 0),
           "bid": bid, "ask": ask, "oi": q.get("oi", 0), "prev_close": prev,
           "change_pct": round((ltp - prev) / prev * 100, 4) if prev else 0,
           # after the close Upstox's book is one-sided (bid 0): no spread then, not 100 %
           "spread_pct": round((ask - bid) / ltp * 100, 4) if ltp > 0 and bid > 0 and ask > 0 else 0,
           "timestamp": q.get("timestamp") or datetime.utcnow().isoformat() + "Z", "provider": "upstox"}
    cas = {k: q.get(k) for k in CAS_FIELDS if q.get(k) is not None}
    if cas.get("indicative_equilibrium_price"):
        out["closing_auction"] = cas
    return out


def _candles(data: dict, symbol: str) -> List[Dict[str, Any]]:
    out = []
    for c in data.get("candles") or []:
        ts = int(datetime.fromisoformat(c[0]).timestamp())   # epoch seconds, as Fyers returns
        row = {"timestamp": ts, "open": c[1], "high": c[2], "low": c[3], "close": c[4], "volume": c[5], "symbol": symbol}
        if len(c) > 6:
            row["oi"] = c[6]
        out.append(row)
    return sorted(out, key=lambda r: r["timestamp"])           # Upstox sends newest first


def _leg(o: Optional[dict]) -> dict:
    md, g = (o or {}).get("market_data") or {}, (o or {}).get("option_greeks") or {}
    return {"ltp": md.get("ltp"), "oi": md.get("oi"), "iv": g.get("iv"), "volume": md.get("volume"),
            "prev_oi": md.get("prev_oi"), "instrument_key": (o or {}).get("instrument_key")}
