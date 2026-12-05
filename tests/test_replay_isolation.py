"""Replay alerts stay out of the app's databases; live alerts are labelled by the provider that served the data."""
import sqlite3

import pytest

from data.ingest.market_data import MarketDataRouter, config, live_source


def test_replay_refuses_without_or_with_an_app_database(tmp_path, monkeypatch):
    from desktop import settings
    from tools.real_data_replay import check_database_url
    live = tmp_path / "nirikshak.db"
    monkeypatch.setattr(settings, "load_settings", lambda *a: settings.Settings(db_path=str(live)))
    with pytest.raises(SystemExit, match="set DATABASE_URL explicitly"):
        check_database_url(None)
    with pytest.raises(SystemExit, match="a database the app uses"):
        check_database_url(f"sqlite:///{live.as_posix()}")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit, match="a database the app uses"):
        check_database_url("sqlite:///sentinel_dev.db")
    ok = f"sqlite:///{(tmp_path / 'replay_alerts.db').as_posix()}"
    assert check_database_url(ok) == ok


def test_legacy_import_never_takes_a_replay_database(tmp_path):
    from desktop.legacy_import import import_legacy_db, should_offer
    src = tmp_path / "sentinel_dev.db"
    con = sqlite3.connect(src)
    con.execute("CREATE TABLE alerts (id TEXT)")
    con.execute("INSERT INTO alerts VALUES ('a')")
    con.commit()
    assert should_offer(src, tmp_path / "target.db")
    con.execute("CREATE TABLE replay_marker (started_at TEXT)")
    con.commit()
    con.close()
    assert not should_offer(src, tmp_path / "target.db")
    with pytest.raises(ValueError, match="real-data replay"):
        import_legacy_db(src, tmp_path / "target.db")
    assert not (tmp_path / "target.db").exists()


def test_report_reads_the_replay_alert_database(tmp_path):
    from tools.real_data_report import replay_alerts
    db = tmp_path / "replay.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE alerts (source TEXT, event_date TEXT, pattern_type TEXT, severity TEXT)")
    con.executemany("INSERT INTO alerts VALUES (?, ?, ?, ?)", [
        ("eod_daily", "2024-03-01", "circuit_streak", "high"), ("eod_daily", "2025-01-02", "circuit_streak", "low"),
        ("eod_daily", "2025-02-03", "l3_anomaly", "medium"), ("live_fyers", "2026-11-05", "volume_spike", "high")])
    con.commit()
    con.close()
    r = replay_alerts(db)
    assert r["total"] == 3 and (r["first"], r["last"]) == ("2024-03-01", "2025-02-03")
    assert r["by_year"] == [("2024", 1), ("2025", 2)] and r["by_pattern"][0] == ("circuit_streak", 2, 1)
    assert replay_alerts(tmp_path / "missing.db") is None


class P:
    def __init__(self, name, fail=False):
        self.name, self.fail = name, fail

    def get_history(self, symbol, **kw):
        if self.fail:
            raise RuntimeError("Fyers login expired")
        return [{"close": 1}]

    def get_quotes_normalized(self, symbols):
        return [{"symbol": s, "ltp": 1.0} for s in symbols]


def test_live_alerts_are_labelled_by_the_serving_provider():
    r = MarketDataRouter({"fyers": P("fyers"), "upstox": P("upstox")}, config())
    r.get_history("NSE:A-EQ")                                        # history: Upstox first
    assert live_source(r, "history") == "live_upstox"
    r.get_quotes_normalized(["NSE:A-EQ"])                            # quotes: Fyers first
    assert live_source(r, "quotes") == "live_fyers"
    assert live_source(r, "history", "eod_history") == "eod_history"  # EOD scans keep their label
    assert live_source(object(), "history") == "live_fyers"          # a plain adapter / test fake
    r2 = MarketDataRouter({"fyers": P("fyers", fail=True), "upstox": P("upstox")},
                          {**config(), "routes": {**config()["routes"], "history": ["fyers", "upstox"]}})
    r2.get_history("NSE:A-EQ")
    assert live_source(r2, "history") == "live_upstox"               # fell back → labelled by who answered


def test_live_upstox_is_a_real_source():
    from app.nirikshak_ai.schema import is_demo_source
    from app.services.alerts_service import SCAN_SOURCES, VALID_SOURCES
    assert not is_demo_source("live_upstox") and "live_upstox" in VALID_SOURCES and "live_upstox" in SCAN_SOURCES
