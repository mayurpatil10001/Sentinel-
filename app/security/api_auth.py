"""
API key protection for NIRIKSHAK's own API.
============================================

This is NOT a broker credential. Fyers/Upstox keys let NIRIKSHAK pull market
data; SENTINEL_API_KEY protects the endpoints that change state (POST/PATCH)
or expose sensitive data (evidence logs, the evidence-access audit).

Behaviour (build prompt Phase 0, item 6)
----------------------------------------
  SENTINEL_API_KEY set     → protected requests must send `X-API-Key: <key>`
                              (401 otherwise).
  SENTINEL_API_KEY not set → protected endpoints return 503 with a message
                              saying how to configure the key.

The env var name is SENTINEL_API_KEY (the spec's NIRIKSHAK_API_KEY was
overridden by the project owner).
"""
import hmac
import os
from typing import Optional

from fastapi import Header, HTTPException

API_KEY_ENV = "SENTINEL_API_KEY"


def _configured_key() -> str:
    return os.environ.get(API_KEY_ENV, "").strip()


def require_api_key(
    x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
) -> None:
    """FastAPI dependency for protected endpoints."""
    key = _configured_key()
    if not key:
        raise HTTPException(
            status_code=503,
            detail=(
                f"This endpoint is disabled because {API_KEY_ENV} is not set. "
                f"Set {API_KEY_ENV} in .env on the server and send it as the "
                "X-API-Key header."
            ),
        )
    if x_api_key is None or not hmac.compare_digest(x_api_key.encode(), key.encode()):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid X-API-Key header.",
            headers={"WWW-Authenticate": "X-API-Key"},
        )
