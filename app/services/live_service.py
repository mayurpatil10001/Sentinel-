"""
Live market service: Fyers API v3 auth flow, connection status, quotes, depth,
option chain, history and the default watchlist. Moved out of
app/api/live_market.py. Raises app.services.errors types; never HTTP types.
"""
import logging
from typing import List, Optional

from data.ingest.errors import BrokerAuthError, BrokerStreamError
from data.ingest.fyers_auth import FyersAuthError, FyersAuthManager
from data.ingest.fyers_stream import get_fyers_adapter

from app.services.errors import ServiceError, Unauthorized, Unavailable, UpstreamError

logger = logging.getLogger(__name__)

# Default Sentinel watchlist — covers key NSE instruments for surveillance
DEFAULT_WATCHLIST = [
    "NSE:NIFTY50-INDEX",
    "NSE:NIFTYBANK-INDEX",
    "NSE:RELIANCE-EQ",
    "NSE:TCS-EQ",
    "NSE:HDFCBANK-EQ",
    "NSE:INFY-EQ",
    "NSE:ICICIBANK-EQ",
    "NSE:AXISBANK-EQ",
    "NSE:KOTAKBANK-EQ",
    "NSE:SBIN-EQ",
    "NSE:WIPRO-EQ",
    "NSE:LT-EQ",
    "NSE:BAJFINANCE-EQ",
    "NSE:MARUTI-EQ",
    "NSE:TATASTEEL-EQ",
]


def require_connection():
    """Return the Fyers adapter, or raise Unavailable if today's token is missing."""
    adapter = get_fyers_adapter()
    status = adapter.get_connection_status()
    if not status["token_valid"]:
        raise Unavailable({
            "error": "fyers_not_authenticated",
            "message": (
                "Fyers API token is missing or expired. "
                "Call POST /api/live/authenticate to get the login URL, "
                "open it in your browser, then call POST /api/live/token "
                "with the auth_code from the redirect URL."
            ),
            "authenticate_endpoint": "/api/live/authenticate",
            "token_endpoint": "/api/live/token",
        })
    return adapter


def _broker(fn, *args, **kwargs):
    """Map broker SDK errors to service errors (401 auth / 502 upstream)."""
    try:
        return fn(*args, **kwargs)
    except BrokerAuthError as exc:
        raise Unauthorized(str(exc))
    except BrokerStreamError as exc:
        raise UpstreamError(str(exc))


def generate_auth_url() -> dict:
    """Step 1 of the Fyers OAuth flow: the login URL to open in a browser."""
    try:
        url = FyersAuthManager().generate_auth_url()
    except Exception as exc:
        raise ServiceError(str(exc))
    return {
        "auth_url": url,
        "instructions": (
            "Open auth_url in your browser. After Fyers login and redirect, "
            "copy the auth_code query parameter from the redirect URL and "
            "POST it to /api/live/token."
        ),
    }


def exchange_token(auth_code: str) -> dict:
    """Step 2: exchange the auth_code for today's access token (stored on disk)."""
    try:
        token = FyersAuthManager().exchange_code_for_token(auth_code)
        # Invalidate the cached client so it picks up the new token
        from data.ingest import fyers_stream as _fs
        with _fs._adapter_lock:
            _fs._adapter_instance = None
    except FyersAuthError as exc:
        raise Unauthorized(str(exc))
    except Exception as exc:
        raise ServiceError(str(exc))
    return {
        "status": "ok",
        "message": "Fyers access token obtained and stored. Live data endpoints are now active.",
        "token_preview": token[:8] + "..." if len(token) > 8 else token,
    }


def connection_status() -> dict:
    """Fyers connection health + token validity. Safe to call without auth."""
    status = get_fyers_adapter().get_connection_status()
    return {
        **status,
        "default_watchlist": DEFAULT_WATCHLIST,
        "auth_instructions": (
            "If token_valid is false, call POST /api/live/authenticate "
            "then POST /api/live/token with the auth_code."
        ),
    }


def quotes(symbols: Optional[List[str]] = None) -> dict:
    """Real-time LTP/OHLCV/bid/ask/volume/OI. Defaults to the Sentinel watchlist."""
    adapter = require_connection()
    q = _broker(adapter.get_quotes_normalized, symbols or DEFAULT_WATCHLIST)
    return {"status": "ok", "count": len(q), "quotes": q, "source": "Fyers API v3"}


def market_depth(symbol: str) -> dict:
    adapter = require_connection()
    depth = _broker(adapter.get_market_depth, symbol)
    return {"status": "ok", "depth": depth, "source": "Fyers API v3"}


def option_chain(underlying: str = "NSE:NIFTY50-INDEX", strikes: int = 10) -> dict:
    adapter = require_connection()
    chain = _broker(adapter.get_option_chain, underlying, strike_count=strikes)
    return {"status": "ok", "option_chain": chain, "source": "Fyers API v3"}


def history(
    symbol: str, resolution: str = "D", days: int = 30,
    from_date: Optional[str] = None, to_date: Optional[str] = None,
) -> dict:
    adapter = require_connection()
    bars = _broker(
        adapter.get_history,
        symbol=symbol, resolution=resolution, days=days, from_date=from_date, to_date=to_date,
    )
    return {
        "status": "ok",
        "symbol": symbol,
        "resolution": resolution,
        "count": len(bars),
        "bars": bars,
        "source": "Fyers API v3",
    }


def watchlist() -> dict:
    """
    Live quotes for the default watchlist. If Fyers is not authenticated,
    returns placeholder rows with null prices (not an error).
    """
    def placeholders(status: str, message: str) -> dict:
        rows = [
            {"symbol": s, "ltp": None, "change_pct": None, "volume": None, "oi": None,
             "source": status}
            for s in DEFAULT_WATCHLIST
        ]
        return {"status": status, "message": message, "count": len(rows), "quotes": rows}

    from data.ingest import upstox
    from data.ingest.market_data import get_router, preferred
    fyers_ok = False
    try:
        adapter = get_fyers_adapter()
        status = adapter.get_connection_status()
        fyers_ok = bool(status["token_valid"])
    except Exception as exc:  # credentials missing in .env, SDK not installed, ...
        if not upstox.token():
            return placeholders("unavailable", f"Fyers unavailable: {exc}")
    # Upstox chosen in Settings, or Fyers not logged in: the router serves the chosen provider, the other as fallback
    if upstox.token() and (preferred() == "upstox" or not fyers_ok):
        router = get_router()
        try:
            q = router.get_quotes_normalized(DEFAULT_WATCHLIST)
        except Exception as exc:      # Upstox errors are already masked
            return placeholders("error", str(exc))
        name = router.last.get("quotes", "")
        return {"status": "ok", "count": len(q), "quotes": q,
                "source": "Upstox API" if name == "upstox" else "Fyers API v3"}

    if not status["token_valid"]:
        return placeholders(
            "not_connected", "Fyers not authenticated. Call POST /api/live/authenticate to connect."
        )

    try:
        q = adapter.get_quotes_normalized(DEFAULT_WATCHLIST)
        return {"status": "ok", "count": len(q), "quotes": q, "source": "Fyers API v3"}
    except (BrokerAuthError, BrokerStreamError) as exc:
        return placeholders("error", str(exc))
