"""
tests/test_api_auth.py
======================
X-API-Key protection (app/security/api_auth.py) and CORS (app/main.py).

  - SENTINEL_API_KEY set: protected routes need the right X-API-Key (401 otherwise).
  - SENTINEL_API_KEY unset: protected routes return 503 with a clear message.
  - Read-only routes stay open.
  - CORS only allows the configured origins.
"""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.security.api_auth as api_auth
from app.db.models import Base
from app.db.session import get_db
from app.main import app

KEY = "test-key-0123456789"

PROTECTED = [
    ("post", "/detect/spoofing", {"instrument_id": "missing", "window_minutes": 15}),
    ("get", "/alerts/missing/evidence-log", None),
    ("patch", "/api/alerts/missing/status", {"new_status": "closed", "notes": ""}),
    ("post", "/api/alerts/missing/escalate-to-sebi", None),
    ("get", "/api/audit/evidence-access", None),
    ("post", "/api/live/scan?max_symbols=1", None),
    ("post", "/api/live/scan/RELIANCE", None),
    ("post", "/api/live/authenticate", None),
    ("post", "/api/live/token", {"auth_code": "x"}),
]


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Stub the Fyers calls behind protected routes so no test reaches the network."""
    import app.services.scan_service as live_detect
    import app.services.live_service as live_market

    class FakeAuth:
        def generate_auth_url(self):
            return "https://example.invalid/login"

        def exchange_code_for_token(self, code):
            return "fake-token-123456"

    monkeypatch.setattr(live_market, "FyersAuthManager", FakeAuth)
    monkeypatch.setattr(live_detect, "_run_scan", lambda db, symbols, mode, **kw: {
        "scan_id": "x", "symbols_scanned": 0, "alerts_created": 0,
        "alerts_updated": 0, "detections": [],
    })


@pytest.fixture
def client():
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    app.dependency_overrides[get_db] = lambda: session
    try:
        # Not used as a context manager, so the lifespan (scheduler) never starts.
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_db, None)
        session.close()


def _call(client, method, path, body, headers=None):
    kwargs = {"headers": headers or {}}
    if body is not None:
        kwargs["json"] = body
    return getattr(client, method)(path, **kwargs)


@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_key_set_missing_key_is_401(client, monkeypatch, method, path, body):
    monkeypatch.setenv(api_auth.API_KEY_ENV, KEY)
    assert _call(client, method, path, body).status_code == 401


@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_key_set_wrong_key_is_401(client, monkeypatch, method, path, body):
    monkeypatch.setenv(api_auth.API_KEY_ENV, KEY)
    assert _call(client, method, path, body, {"X-API-Key": "wrong"}).status_code == 401


@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_key_set_right_key_passes_auth(client, monkeypatch, method, path, body):
    monkeypatch.setenv(api_auth.API_KEY_ENV, KEY)
    # Past auth the handler runs: 404 for the unknown alert, 503 for no Fyers, etc.
    resp = _call(client, method, path, body, {"X-API-Key": KEY})
    assert resp.status_code != 401
    assert api_auth.API_KEY_ENV + " is not set" not in resp.text


@pytest.mark.parametrize("method,path,body", PROTECTED)
def test_no_key_configured_is_503(client, monkeypatch, method, path, body):
    monkeypatch.delenv(api_auth.API_KEY_ENV, raising=False)
    resp = _call(client, method, path, body, {"X-API-Key": "anything"})
    assert resp.status_code == 503
    assert api_auth.API_KEY_ENV in resp.json()["detail"]


def test_every_state_changing_route_requires_the_key():
    # Guards future endpoints too: any POST/PATCH/PUT/DELETE must be protected.
    from fastapi.routing import APIRoute

    unprotected = [
        f"{sorted(r.methods)} {r.path}"
        for r in app.routes
        if isinstance(r, APIRoute) and r.methods & {"POST", "PATCH", "PUT", "DELETE"}
        and not any(d.call is api_auth.require_api_key for d in r.dependant.dependencies)
    ]
    assert unprotected == []


def test_read_only_routes_stay_open(client, monkeypatch):
    monkeypatch.setenv(api_auth.API_KEY_ENV, KEY)
    for path in ("/health", "/api/alerts", "/alerts", "/api/instruments", "/api/system/mode"):
        assert client.get(path).status_code == 200, path


def test_cors_allows_local_origin_only(client):
    preflight = {
        "Access-Control-Request-Method": "PATCH",
        "Access-Control-Request-Headers": "X-API-Key, Content-Type",
    }
    ok = client.options("/api/alerts/x/status", headers={"Origin": "http://localhost:8000", **preflight})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:8000"
    assert "access-control-allow-credentials" not in ok.headers

    other_port = client.options("/api/alerts/x/status", headers={"Origin": "http://127.0.0.1:5173", **preflight})
    assert other_port.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"

    for origin in ("https://evil.example", "http://localhost.evil.example", "https://localhost"):
        resp = client.options("/api/alerts/x/status", headers={"Origin": origin, **preflight})
        assert "access-control-allow-origin" not in resp.headers, origin


def test_full_scan_is_post_only(client, monkeypatch):
    # The scan writes alerts, so it must not be reachable via GET.
    monkeypatch.setenv(api_auth.API_KEY_ENV, KEY)
    assert client.get("/api/live/scan?max_symbols=1", headers={"X-API-Key": KEY}).status_code == 405
    assert client.post("/api/live/scan?max_symbols=1", headers={"X-API-Key": KEY}).status_code == 200
