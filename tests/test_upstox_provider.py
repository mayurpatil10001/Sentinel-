"""Upstox provider, routing, fallback and cross-check — recorded Upstox responses (tests/fixtures/upstox, recorded
2026-12-06), never the network or the real token."""
import ast
import base64
import json
from datetime import date
from pathlib import Path

import pytest

from data.ingest import upstox
from data.ingest.errors import BrokerAuthError, BrokerStreamError
from data.ingest.market_data import MarketDataRouter, config
from data.ingest.upstox import RateLimiter, UpstoxMarketDataAdapter

FIX = Path(__file__).parent / "fixtures" / "upstox"
TOKEN = "test-token-not-real-0123456789"


class Resp:
    def __init__(self, status, body=None, content=b""):
        self.status_code, self._body, self.content = status, body, content

    def json(self):
        return self._body


def recorded(calls, status=200):
    def get(url, headers, params, timeout):
        calls.append((url, headers, params))
        if url == upstox.MASTER_URL:
            return Resp(200, content=(FIX / "NSE.json.gz").read_bytes())
        if "expired-instruments" in url:                     # this account has no Upstox Plus plan: refused
            return Resp(401, json.loads((FIX / "error_plus_only.json").read_text()))
        name = "quotes" if "market-quote/quotes" in url else "option_chain" if "option/chain" in url else "candles"
        return Resp(status, json.loads((FIX / ("error_401" if status == 401 else name)).with_suffix(".json").read_text()))
    return get


@pytest.fixture
def up(monkeypatch, tmp_path):
    monkeypatch.setenv(upstox.TOKEN_ENV, TOKEN)
    calls = []
    a = UpstoxMarketDataAdapter(get=recorded(calls), data_dir=tmp_path,
                                limiter=RateLimiter(clock=lambda: 0.0, sleep=lambda s: None, limits=((10**6, 1.0),)))
    a.calls = calls
    return a


def test_every_upstox_http_call_is_a_get():
    """Fails if data/ingest/upstox.py ever sends anything but GET (the Analytics Token is read-only anyway)."""
    tree = ast.parse(Path(upstox.__file__).read_text(encoding="utf-8"))
    bad = [n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
           and n.func.attr in ("post", "put", "patch", "delete", "request", "Session", "urlopen")]
    gets = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
            and n.func.attr == "get" and isinstance(n.func.value, ast.Name) and n.func.value.id == "requests"]
    assert bad == [] and len(gets) == 1


def test_quotes_map_to_fyers_shape_with_closing_auction(up):
    q = {x["symbol"]: x for x in up.get_quotes_normalized(["NSE:RELIANCE-EQ", "NSE:SBIN-EQ"])}
    r = q["NSE:RELIANCE-EQ"]
    assert r["ltp"] == 1341.6 and r["prev_close"] == 1335.7 and r["open_price"] == 1335.5 and r["volume"] == 16641669
    # recorded after the close: the book is one-sided (bid 0, ask = close), so no spread rather than 100 %
    assert (r["bid"], r["ask"], r["spread_pct"]) == (0.0, 1341.6, 0)
    # outside the auction Upstox sends the indicative fields as 0: nothing to store
    assert "closing_auction" not in r and "closing_auction" not in q["NSE:SBIN-EQ"]
    raw = json.loads((FIX / "quotes.json").read_text())["data"]["NSE_EQ:RELIANCE"]
    during = upstox._quote({**raw, "indicative_equilibrium_price": 1342.05, "indicative_equilibrium_quantity": 81234},
                           "NSE:RELIANCE-EQ")
    assert during["closing_auction"] == {"indicative_equilibrium_price": 1342.05, "indicative_equilibrium_quantity": 81234,
                                         "indicative_imbalance_quantity_total": raw["indicative_imbalance_quantity_total"],
                                         "indicative_imbalance_quantity_market": raw["indicative_imbalance_quantity_market"],
                                         "reference_price": 1337.0, "cas_eligible": True}
    url, headers, params = up.calls[-1]
    assert url.endswith("/v3/market-quote/quotes") and params["instrument_key"] == "NSE_EQ|INE002A01018,NSE_EQ|INE062A01020"
    assert headers["Authorization"] == f"Bearer {TOKEN}"


def test_history_is_oldest_first_epoch_seconds(up):
    h = up.get_history("NSE:RELIANCE-EQ", from_date="2026-12-01", to_date="2026-12-04")
    assert [b["close"] for b in h] == [1396.2, 1382.6, 1383.4, 1369.1, 1349.1, 1335.7, 1341.6]   # oldest first
    assert isinstance(h[0]["timestamp"], int) and h[-1]["volume"] == 16641669
    assert "/v3/historical-candle/NSE_EQ%7CINE002A01018/days/1/2026-12-04/2026-12-01" in up.calls[-1][0]


def test_option_chain_parses_with_the_fyers_parser(up, monkeypatch):
    from app.detection.fyers_adapters import _parse_fyers_chain
    monkeypatch.setattr(up, "nearest_expiry", lambda key, today=None: date(2026, 12, 8))
    df = _parse_fyers_chain(up.get_option_chain("NSE:NIFTY50-INDEX", strike_count=2)["raw"], "NIFTY")
    assert len(df) == 10 and set(df["option_type"]) == {"CE", "PE"} and df["underlying_value"].iloc[0] == 25698.9
    assert sorted(df["strike"].unique()) == [25600.0, 25650.0, 25700.0, 25750.0, 25800.0]       # ±2 around spot
    assert df.loc[(df.strike == 25700) & (df.option_type == "PE"), "oi"].item() == 8473075


def test_instrument_keys_from_the_master(up):
    assert up.instrument_key("NSE:NIFTY50-INDEX") == "NSE_INDEX|Nifty 50"
    assert up.instrument_key("NSE:NIFTY26DECFUT") == "NSE_FO|58875"
    assert up.instrument_key("NSE:INFY-EQ") == "NSE_EQ|INE009A01021"
    assert up.nearest_expiry("NSE_INDEX|Nifty 50", date(2026, 12, 5)) == date(2026, 12, 8)


def test_plus_plan_refusal_is_reported_not_counted_as_a_failure(up):
    with pytest.raises(upstox.UpstoxPlanError, match="needs the Upstox Plus plan"):
        up.expired_expiries("NSE_INDEX|Nifty 50")
    assert up._circuit_breaker.consecutive_failures == 0 and up.failures_total == 0


def test_token_is_masked_and_auth_error_raised(up, monkeypatch):
    up._http = recorded(up.calls, status=401)
    with pytest.raises(BrokerAuthError) as e:
        up.get_quotes_normalized(["NSE:SBIN-EQ"])
    assert TOKEN not in str(e.value) and "UDAPI100050" in str(e.value) and "Kite" not in str(e.value)

    def boom(url, headers, params, timeout):
        raise OSError(f"connection reset while sending {headers['Authorization']}")
    up._http = boom
    with pytest.raises(BrokerStreamError) as e:
        up._get("/v3/market-quote/quotes")
    assert TOKEN not in str(e.value) and "***" in str(e.value) and TOKEN not in (up.last_error or "")


def test_no_token_means_auth_error_without_a_call(monkeypatch, tmp_path):
    monkeypatch.delenv(upstox.TOKEN_ENV, raising=False)
    calls = []
    with pytest.raises(BrokerAuthError):
        UpstoxMarketDataAdapter(get=recorded(calls), data_dir=tmp_path)._get("/v3/market-quote/quotes")
    assert calls == []


def test_token_expiry_from_jwt_or_env_and_warning(monkeypatch):
    claims = base64.urlsafe_b64encode(json.dumps({"exp": 1798675200}).encode()).decode().rstrip("=")
    assert upstox.token_expiry(f"h.{claims}.s") == date(2026, 12, 31)
    monkeypatch.setenv(upstox.EXPIRY_ENV, "2027-01-02")
    assert upstox.token_expiry("opaque") == date(2027, 1, 2)
    monkeypatch.setenv(upstox.TOKEN_ENV, "opaque")
    s = UpstoxMarketDataAdapter(get=None).get_connection_status()
    assert s["token_expires"] == "2027-01-02" and "opaque" not in json.dumps(s)
    assert s["expiry_warning"] == ((date(2027, 1, 2) - date.today()).days <= 30)


def test_rate_limiter_waits_when_a_window_is_full():
    t, slept = [0.0], []
    rl = RateLimiter(limits=((2, 1.0), (3, 60.0)), clock=lambda: t[0], sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)))
    for _ in range(4):
        rl.wait()
    assert slept == [1.0, 59.0]


class Fake:
    def __init__(self, name, ltp=100.0, fail=False):
        self.name, self.ltp, self.fail, self.calls = name, ltp, fail, 0

    def get_quotes_normalized(self, symbols):
        self.calls += 1
        if self.fail:
            raise RuntimeError(f"{self.name} circuit OPEN")
        return [{"symbol": s, "ltp": self.ltp} for s in symbols]

    def get_history(self, symbol, **kw):
        self.calls += 1
        if self.fail:
            raise BrokerAuthError("login needed")
        return [{"close": 1, "by": self.name}]

    def get_connection_status(self):
        return {"source": self.name}


def test_routing_per_data_type_and_fallback_is_recorded():
    f, u = Fake("fyers"), Fake("upstox")
    r = MarketDataRouter({"fyers": f, "upstox": u}, config())
    r.get_quotes_normalized(["NSE:A-EQ"])
    assert r.get_history("NSE:A-EQ")[0]["by"] == "upstox"            # history: Upstox first (no daily login)
    f.fail = True
    r.get_quotes_normalized(["NSE:A-EQ"])
    rec = r.take_served()
    assert rec["served"] == {"quotes": {"fyers": 1, "upstox": 1}, "history": {"upstox": 1}}
    assert rec["fallbacks"] == ["quotes from upstox after fyers: fyers circuit OPEN"]
    assert r.take_served() == {"served": {}, "fallbacks": []}
    u.fail = True
    with pytest.raises(BrokerStreamError):
        r.get_quotes_normalized(["NSE:A-EQ"])


def test_fyers_alone_behaves_as_before():
    f = Fake("fyers")
    r = MarketDataRouter({"fyers": f}, config())
    assert r.get_history("NSE:A-EQ")[0]["by"] == "fyers" and r.cross_check(["NSE:A-EQ"]) is None


def test_cross_check_marks_degraded_over_half_a_percent():
    syms = [f"NSE:S{i}-EQ" for i in range(7)]
    ok = MarketDataRouter({"fyers": Fake("fyers", 100.0), "upstox": Fake("upstox", 100.4)}, config()).cross_check(syms)
    assert ok["quality"] == "ok" and len(ok["diffs"]) == 5
    bad = MarketDataRouter({"fyers": Fake("fyers", 100.0), "upstox": Fake("upstox", 100.6)}, config()).cross_check(syms)
    assert bad["quality"] == "degraded" and "Fyers 100.0 vs Upstox 100.6 (0.6%)" in bad["detail"]


def test_sources_row_shows_expiry_warning_never_the_token(monkeypatch):
    from data.ingest import market_data
    from app.services.system_service import _upstox_row
    monkeypatch.setenv(upstox.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(upstox.EXPIRY_ENV, (date.today() + __import__("datetime").timedelta(days=12)).isoformat())
    monkeypatch.setattr(market_data, "_upstox", None)
    row = _upstox_row()
    assert "12 days" in row["note"] and "renew" in row["note"] and row["degraded"] and TOKEN not in json.dumps(row)
    assert "history" in row["description"]


def test_expiry_backtest_rebuilds_eod_chains_from_expired_candles():
    from tools.upstox_expiry_backtest import chain_days
    ts = lambda d: int(__import__("datetime").datetime(2026, 11, d, 15, 30).timestamp())

    class Up:
        def expired_contracts(self, key, expiry, kind):
            if kind == "future":
                return [{"instrument_key": "FUT"}]
            return [{"instrument_key": f"{t}{s}", "strike_price": s, "instrument_type": t}
                    for s in (25900, 26000, 26100) for t in ("CE", "PE")]

        def expired_candles(self, key, interval, start, end):
            if key == "FUT":
                return [{"timestamp": ts(d), "close": 26000.0 + d} for d in (20, 21, 24)]
            return [{"timestamp": ts(d), "close": 10.0, "oi": 1000 * d} for d in (20, 21, 24)]

    days = chain_days(Up(), "NSE_INDEX|Nifty 50", "2026-11-24", strikes=1, days=2)
    assert [d.day for d in days] == [21, 24]
    df = days[date(2026, 11, 24)]
    assert len(df) == 4 and df["underlying_value"].iloc[0] == 26024.0 and set(df["option_type"]) == {"CE", "PE"}


def test_closing_auction_values_are_stored_only_during_the_auction(memory_db):
    from datetime import datetime
    from app.db.models import ClosingAuctionSnapshot
    from app.services import scan_service

    class Up(Fake):
        def get_quotes_normalized(self, symbols):
            return [{"symbol": s, "ltp": 100.0, "prev_close": 99.0,
                     "closing_auction": {"indicative_equilibrium_price": 100.2, "reference_price": 99.9}} for s in symbols]

    r = MarketDataRouter({"fyers": Fake("fyers"), "upstox": Up("upstox")}, config())
    syms = ["NSE:RELIANCE-EQ", "NSE:NIFTY50-INDEX"]
    memory_db = memory_db()                                  # the fixture is a session factory
    assert scan_service._closing_auction(memory_db, r, syms, "s1", datetime(2026, 12, 4, 14, 50)) == 0
    assert scan_service._closing_auction(memory_db, r, syms, "s1", datetime(2026, 12, 4, 15, 22)) == 1
    row = memory_db.query(ClosingAuctionSnapshot).one()
    assert row.symbol == "RELIANCE" and row.indicative_equilibrium_price == 100.2 and row.scan_run_id == "s1"
    memory_db.close()


def test_the_real_token_never_reaches_a_test():
    import os
    from data.ingest.market_data import get_router
    assert not os.environ.get(upstox.TOKEN_ENV) and "upstox" not in get_router().providers


def test_provider_chosen_in_settings_goes_first_for_every_type(monkeypatch):
    f, u = Fake("fyers"), Fake("upstox")
    r = MarketDataRouter({"fyers": f, "upstox": u}, config())
    monkeypatch.setenv("NIRIKSHAK_DATA_PROVIDER", "upstox")
    r.get_quotes_normalized(["NSE:A-EQ"])
    assert (f.calls, u.calls) == (0, 1) and r.order("option_chain") == ["upstox", "fyers"]
    monkeypatch.setenv("NIRIKSHAK_DATA_PROVIDER", "fyers")
    assert r.get_history("NSE:A-EQ")[0]["by"] == "fyers" and r.order("instruments") == ["upstox"]   # Upstox-only stays
    f.fail = True                                                         # the other one is the fallback
    assert r.get_history("NSE:A-EQ")[0]["by"] == "upstox"
    monkeypatch.setenv("NIRIKSHAK_DATA_PROVIDER", "kite")                 # unknown → the config order
    assert r.order("history") == ["upstox", "fyers"]


def test_watchlist_quotes_come_from_upstox_when_chosen(monkeypatch):
    import data.ingest.market_data as md
    from app.services import live_service

    class FyersOk(Fake):
        def get_connection_status(self):
            return {"token_valid": True}
    f, u = FyersOk("fyers", ltp=1.0), Fake("upstox", ltp=2.0)
    monkeypatch.setenv(upstox.TOKEN_ENV, TOKEN)
    monkeypatch.setattr(live_service, "get_fyers_adapter", lambda: f)
    monkeypatch.setattr(md, "_router", MarketDataRouter({"fyers": f, "upstox": u}, config()))
    monkeypatch.setenv("NIRIKSHAK_DATA_PROVIDER", "upstox")
    res = live_service.watchlist()
    assert res["source"] == "Upstox API" and res["quotes"][0]["ltp"] == 2.0 and f.calls == 0
