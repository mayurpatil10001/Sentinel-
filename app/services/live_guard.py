"""
Live-mode guard: synthetic / test symbols can never be written in live mode (alerts, near-misses, EOD and
emerging-pattern instruments). Live mode = SENTINEL_MODE=live (set by the desktop from its settings).

A symbol is allowed in live mode only if it is in the real universe: the scan watchlist, the option-chain
underlyings, or the CM bhavcopy of the latest stored trading day — and it is not a known demo/test symbol.
Background (2026-11-30): a test wrote a TINYPUMP near-miss into the repo's default sentinel_dev.db, and the
desktop's legacy import then copied it into the live database.
"""
from __future__ import annotations

import logging
import os
import threading

logger = logging.getLogger(__name__)

# demo generators and test fixtures (demo/, tests/)
DEMO_SYMBOLS = frozenset({
    "TINYPUMP", "CIRCUITCO", "INSIDERCO", "WASHCO", "DEMOCO", "XYZSTOCK", "TESTCO", "PUMPED", "ILLIQ", "LIQUID",
    "NEWCO", "EODONLY",
})
_cache: dict = {}
_lock = threading.Lock()


class SyntheticInLiveMode(ValueError):
    pass


def live_mode() -> bool:
    return os.environ.get("SENTINEL_MODE", "").strip().lower() == "live"


def _universe() -> frozenset:
    from app.detection.fyers_adapters import OPTION_CHAIN_UNDERLYINGS
    from app.services.scan_service import SCAN_WATCHLIST
    syms = {s for s, *_ in SCAN_WATCHLIST} | set(OPTION_CHAIN_UNDERLYINGS)
    try:
        from app.platform.profile import get_platform
        ms = get_platform().market_store
        days = ms.dates("cm_bhavcopy")
        if days:
            key = ("cm", days[-1])
            with _lock:
                if key not in _cache:
                    _cache.clear()
                    _cache[key] = frozenset(ms.read("cm_bhavcopy", days[-1], days[-1], columns=["symbol"])["symbol"])
                syms |= _cache[key]
    except Exception as e:      # no market store: the watchlist and underlyings still define the universe
        logger.debug("live guard: CM universe unavailable: %s", e)
    return frozenset(syms)


def allowed(symbol: str) -> bool:
    """True outside live mode; in live mode only real, non-demo symbols."""
    if not live_mode():
        return True
    s = (symbol or "").strip().upper()
    return s not in DEMO_SYMBOLS and s in _universe()


def check(symbol: str, what: str) -> None:
    if not allowed(symbol):
        logger.warning("Live mode: refused to write %s for non-live symbol %r", what, symbol)
        raise SyntheticInLiveMode(f"live mode: {symbol!r} is not a live market symbol; {what} not written")
