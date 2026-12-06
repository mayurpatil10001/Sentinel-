"""
MarketDataProvider: the interface the scan and detectors use, with Fyers and Upstox behind it.

Every provider returns the shapes the Fyers adapter always returned (normalised quotes keyed by Fyers symbols,
candle dicts, option-chain {"underlying", "raw", "timestamp"}), so detectors don't know which one served the data.
The router picks providers per data type from config/market_data.yaml, falls back to the next one when a call
fails (auth, error, open circuit breaker), and records which provider served what. With no Upstox token it is
Fyers alone, as before.
"""
from __future__ import annotations

import logging
import os
import threading
from abc import ABC, abstractmethod
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_CONFIG = Path(__file__).resolve().parents[2] / "config" / "market_data.yaml"
DEFAULT_ROUTES = {"quotes": ["fyers", "upstox"], "option_chain": ["fyers", "upstox"],
                  "history": ["upstox", "fyers"], "intraday": ["upstox", "fyers"], "expired": ["upstox"],
                  "instruments": ["upstox"]}
DEFAULT_CHECK = {"symbols": 5, "max_diff_pct": 0.5}
PROVIDER_ENV = "NIRIKSHAK_DATA_PROVIDER"     # the user's choice in Settings: "fyers" or "upstox"
PROVIDERS = ("fyers", "upstox")


def preferred() -> str:
    """The provider the user chose in Settings; empty = the per-type order in config/market_data.yaml."""
    p = os.environ.get(PROVIDER_ENV, "").strip().lower()
    return p if p in PROVIDERS else ""


class MarketDataProvider(ABC):
    name: str

    @abstractmethod
    def get_quotes_normalized(self, symbols: List[str]) -> List[Dict[str, Any]]: ...

    @abstractmethod
    def get_history(self, symbol: str, resolution: str = "D", days: int = 30, from_date: Optional[str] = None,
                    to_date: Optional[str] = None) -> List[Dict[str, Any]]: ...

    @abstractmethod
    def get_option_chain(self, underlying_symbol: str, strike_count: int = 10) -> Dict[str, Any]: ...

    @abstractmethod
    def get_connection_status(self) -> Dict[str, Any]: ...

    def get_intraday(self, symbol: str, minutes: int = 1) -> List[Dict[str, Any]]:
        raise NotImplementedError(f"{self.name}: no intraday candles")

    def instrument_master(self) -> list:
        raise NotImplementedError(f"{self.name}: no instrument master")

    def futures_quote(self, futures_symbol: str) -> Optional[Dict[str, Any]]:
        """A futures contract is a quote of its own symbol (e.g. NSE:NIFTY25DECFUT)."""
        q = self.get_quotes_normalized([futures_symbol])
        return q[0] if q else None


def config() -> dict:
    try:
        import yaml
        raw = yaml.safe_load(_CONFIG.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        raw = {}
    return {"routes": {**DEFAULT_ROUTES, **(raw.get("routes") or {})},
            "cross_check": {**DEFAULT_CHECK, **(raw.get("cross_check") or {})}}


class MarketDataRouter:
    """Same methods as one provider; each call goes to the first provider for its data type that answers."""

    def __init__(self, providers: Dict[str, Any], cfg: Optional[dict] = None):
        self.providers = providers
        self.cfg = cfg or config()
        self.served: Counter = Counter()          # (data type, provider) → calls served
        self.fallbacks: List[str] = []
        self.last: Dict[str, str] = {}            # data type → provider that served the latest call
        self._lock = threading.Lock()

    def order(self, kind: str) -> List[str]:
        """Providers for `kind`: the user's chosen one first for every type it serves, the other as fallback."""
        names, p = list(self.cfg["routes"].get(kind, [])), preferred()
        if p and p not in names and kind in ("quotes", "option_chain", "history", "intraday"):
            names.append(p)
        return [p] + [n for n in names if n != p] if p in names else names

    def _route(self, kind: str, method: str, *args, **kwargs):
        errors = []
        for name in self.order(kind):
            p = self.providers.get(name)
            if p is None:
                continue
            try:
                out = getattr(p, method)(*args, **kwargs)
            except NotImplementedError:
                continue
            except Exception as e:                # auth, API error, open circuit → next provider
                errors.append(f"{name}: {e}")
                continue
            with self._lock:
                self.served[(kind, name)] += 1
                self.last[kind] = name
                if errors:
                    self.fallbacks.append(f"{kind} from {name} after " + "; ".join(errors))
            return out
        from data.ingest.errors import BrokerStreamError
        raise BrokerStreamError(f"no market-data provider served {kind}: " + ("; ".join(errors) or "none configured"))

    def get_quotes_normalized(self, symbols):
        return self._route("quotes", "get_quotes_normalized", symbols)

    def get_history(self, symbol, resolution="D", days=30, from_date=None, to_date=None):
        return self._route("history", "get_history", symbol, resolution=resolution, days=days,
                           from_date=from_date, to_date=to_date)

    def get_intraday(self, symbol, minutes=1):
        return self._route("intraday", "get_intraday", symbol, minutes)

    def get_option_chain(self, underlying_symbol, strike_count=10):
        return self._route("option_chain", "get_option_chain", underlying_symbol, strike_count=strike_count)

    def instrument_master(self):
        return self._route("instruments", "instrument_master")

    def take_served(self) -> dict:
        """{"quotes": {"fyers": 3}, …} and the fallbacks since the last call; resets both (one scan's record)."""
        with self._lock:
            out: Dict[str, Dict[str, int]] = {}
            for (kind, name), n in self.served.items():
                out.setdefault(kind, {})[name] = n
            fb, self.served, self.fallbacks = self.fallbacks, Counter(), []
        return {"served": out, "fallbacks": fb}

    def cross_check(self, symbols: List[str]) -> Optional[dict]:
        """LTP of up to N symbols from both providers; over max_diff_pct apart → degraded. None if one is missing."""
        f, u = self.providers.get("fyers"), self.providers.get("upstox")
        if f is None or u is None or not symbols:
            return None
        c = self.cfg["cross_check"]
        syms = list(symbols)[: int(c["symbols"])]
        try:
            a = {q["symbol"]: q.get("ltp") for q in f.get_quotes_normalized(syms)}
            b = {q["symbol"]: q.get("ltp") for q in u.get_quotes_normalized(syms)}
        except Exception as e:
            return {"quality": "unchecked", "detail": f"cross-check not possible: {e}", "diffs": []}
        diffs = []
        for s in syms:
            x, y = a.get(s), b.get(s)
            if x and y:
                diffs.append({"symbol": s, "fyers": x, "upstox": y, "diff_pct": round(abs(x - y) / x * 100, 3)})
        bad = [d for d in diffs if d["diff_pct"] > float(c["max_diff_pct"])]
        detail = "; ".join(f"{d['symbol']} Fyers {d['fyers']} vs Upstox {d['upstox']} ({d['diff_pct']}%)" for d in bad)
        return {"quality": "degraded" if bad else "ok" if diffs else "unchecked", "diffs": diffs,
                "detail": detail or f"{len(diffs)} LTPs agree within {c['max_diff_pct']}%"}

    def get_connection_status(self) -> Dict[str, Any]:
        return {n: p.get_connection_status() for n, p in self.providers.items()}


def live_source(adapter, kind: str, source: str = "live_fyers") -> str:
    """Alert source for live data: live_<provider that served `kind` last>. Other sources (eod_history…) unchanged."""
    if source != "live_fyers" or not isinstance(adapter, MarketDataRouter):
        return source
    return f"live_{adapter.last.get(kind, 'fyers')}"


_router: Optional[MarketDataRouter] = None
_router_lock = threading.Lock()


def get_router() -> MarketDataRouter:
    """Fyers always (its own token check happens per call, as before); Upstox when its token is set."""
    global _router
    with _router_lock:
        if _router is None:
            from data.ingest.fyers_stream import get_fyers_adapter
            from data.ingest import upstox
            providers: Dict[str, Any] = {"fyers": get_fyers_adapter()}
            if upstox.token():
                providers["upstox"] = get_upstox_adapter()
            _router = MarketDataRouter(providers)
        if "upstox" not in _router.providers:           # token added to .env after start-up
            from data.ingest import upstox
            if upstox.token():
                _router.providers["upstox"] = get_upstox_adapter()
    return _router


_upstox = None


def get_upstox_adapter():
    global _upstox
    if _upstox is None:
        from data.ingest.upstox import UpstoxMarketDataAdapter
        _upstox = UpstoxMarketDataAdapter()
    return _upstox
