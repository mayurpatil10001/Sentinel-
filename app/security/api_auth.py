"""
API key protection for NIRIKSHAK's own API.
============================================

This is NOT a broker credential. Fyers/Upstox keys let NIRIKSHAK pull market
data; SENTINEL_API_KEY protects the endpoints that change state or expose
sensitive data (alert lifecycle, SEBI draft generation, scans, the Fyers
session, evidence logs, the evidence-access audit).

Behaviour
---------
  SENTINEL_API_KEY set     → every protected request must send
                              `X-API-Key: <key>` (401 otherwise), from any host.
  SENTINEL_API_KEY not set → protected endpoints only answer requests from
                              this machine (127.0.0.1 / ::1); others get 403.

Caveat: behind a reverse proxy on the same machine every request looks local,
so set SENTINEL_API_KEY in that setup.
"""
import hmac
import os
from typing import Optional

from fastapi import Header, HTTPException, Request

API_KEY_ENV = "SENTINEL_API_KEY"
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _configured_key() -> str:
    return os.environ.get(API_KEY_ENV, "").strip()


def require_api_key(
    request: Request,
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> None:
    """FastAPI dependency for protected endpoints."""
    key = _configured_key()
    if key:
        if x_api_key is None or not hmac.compare_digest(x_api_key.encode(), key.encode()):
            raise HTTPException(
                status_code=401,
                detail="Missing or invalid X-API-Key header.",
                headers={"WWW-Authenticate": "X-API-Key"},
            )
        return

    host = request.client.host if request.client else None
    if host not in _LOOPBACK:
        raise HTTPException(
            status_code=403,
            detail=(
                f"This endpoint is restricted to localhost because {API_KEY_ENV} "
                "is not set. Set it on the server and send it as X-API-Key."
            ),
        )
