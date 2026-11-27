"""
app/api/live_market.py
======================
Live market data endpoints powered by the Fyers API v3.
Thin wrappers over app/services/live_service.py.

Routes
------
GET  /api/live/status           — Fyers connection health + token validity
GET  /api/live/quotes           — Live LTP + OHLCV for a list of symbols
GET  /api/live/depth/{symbol}   — 5-level market depth for one symbol
GET  /api/live/option-chain     — Option chain snapshot for an underlying
GET  /api/live/history          — Historical OHLCV bars
GET  /api/live/watchlist        — Default Sentinel watchlist with live prices
POST /api/live/authenticate     — Step 1: return Fyers auth URL for browser login
POST /api/live/token            — Step 2: exchange auth_code for access token

NOTE: All live endpoints return 503 with actionable message if Fyers token
      is not yet obtained for today. Use /api/live/authenticate → /api/live/token
      to complete the OAuth flow.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.security.api_auth import require_api_key
from app.services import live_service
from app.services.live_service import DEFAULT_WATCHLIST  # noqa: F401  (re-export)

router = APIRouter(prefix="/api/live", tags=["live-market"])


class TokenRequest(BaseModel):
    auth_code: str


@router.post("/authenticate", summary="Generate Fyers login URL (Step 1 of auth)", dependencies=[Depends(require_api_key)])
def generate_auth_url():
    """
    Returns the Fyers OAuth2 login URL. Open it in a browser, log in, copy the
    auth_code from the redirect URL and POST it to /api/live/token.
    """
    return live_service.generate_auth_url()


@router.post("/token", summary="Exchange auth_code for access token (Step 2 of auth)", dependencies=[Depends(require_api_key)])
def exchange_token(body: TokenRequest):
    """Exchange the Fyers auth_code for today's session access token."""
    return live_service.exchange_token(body.auth_code)


@router.get("/status", summary="Fyers connection health")
def get_live_status():
    """Fyers API connection status and token validity. Always safe to call."""
    return live_service.connection_status()


@router.get("/quotes", summary="Live quotes for a list of symbols")
def get_live_quotes(
    symbols: Optional[str] = Query(
        None,
        description="Comma-separated Fyers symbols e.g. NSE:RELIANCE-EQ,NSE:TCS-EQ",
    )
):
    """Real-time quotes; defaults to the Sentinel watchlist if `symbols` is omitted."""
    symbol_list = [s.strip() for s in symbols.split(",") if s.strip()] if symbols else None
    return live_service.quotes(symbol_list)


@router.get("/depth/{symbol:path}", summary="5-level market depth for one symbol")
def get_market_depth(symbol: str):
    """5-level bid/ask ladder, e.g. `/api/live/depth/NSE:RELIANCE-EQ`."""
    return live_service.market_depth(symbol)


@router.get("/option-chain", summary="Option chain snapshot")
def get_option_chain(
    underlying: str = Query("NSE:NIFTY50-INDEX", description="Fyers underlying symbol e.g. NSE:NIFTY50-INDEX"),
    strikes: int = Query(10, description="Number of strikes each side of ATM"),
):
    """Option chain (CE + PE) around ATM for the given underlying."""
    return live_service.option_chain(underlying, strikes)


@router.get("/history", summary="Historical OHLCV bars")
def get_history(
    symbol: str = Query(..., description="Fyers symbol e.g. NSE:RELIANCE-EQ"),
    resolution: str = Query("D", description="Bar resolution: 1 5 15 60 D W M"),
    days: int = Query(30, description="Number of calendar days of history"),
    from_date: Optional[str] = Query(None, description="Start date YYYY-MM-DD"),
    to_date: Optional[str] = Query(None, description="End date YYYY-MM-DD"),
):
    """Historical OHLCV candles for a symbol."""
    return live_service.history(symbol, resolution, days, from_date, to_date)


@router.get("/watchlist", summary="Default Sentinel watchlist with live prices")
def get_watchlist():
    """Watchlist quotes; placeholder rows with null prices when not authenticated."""
    return live_service.watchlist()
