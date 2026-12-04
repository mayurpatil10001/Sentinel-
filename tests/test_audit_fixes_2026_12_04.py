"""One test (or more) per bug of docs/ALERT_AUDIT_2026-12-04.md. Each fails on the code before the fixes."""
import io
import zipfile
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from app.alerts.manager import create_or_update_alert
from app.db.models import Alert, AlertMarketData, AlertStatusEvent, Instrument, InstrumentType, ScanRun
from app.detection.bulk_deal_roundtrip import detect_bulk_deal_roundtrips, everyday_traders
from app.detection.circuit_streaks import detect_circuit_streak
from app.nirikshak_ai.daily_loop import KB, DailyLoop
from app.services import daily_service, scan_service

DAY = date(2026, 12, 2)


@pytest.fixture
def db(memory_db):
    s = memory_db()
    yield s
    s.close()


def _instrument(db, symbol="SBIN", itype=InstrumentType.EQUITY, source="live_fyers", **kw):
    i = Instrument(symbol=symbol, exchange="NSE", instrument_type=itype, source=source, **kw)
    db.add(i)
    db.commit()
    return i


# ── A. the AI runs ────────────────────────────────────────────────────────────
@pytest.fixture
def market(tmp_path, memory_db, monkeypatch):
    import app.db.session as session_mod
    import app.scheduler as sched
    from test_daily_loop_phase_f import DAYS, make
    monkeypatch.setattr(session_mod, "SessionLocal", memory_db)
    monkeypatch.setattr(sched, "SessionLocal", memory_db)
    p, ingest = make(tmp_path)
    yield p, ingest, DAYS
    p.job_runner.shutdown()


def _cycle(p, ingest, day):
    p.clock.set(datetime.combine(day, datetime.min.time()) + timedelta(hours=14))
    return daily_service.run_daily_cycle(p, day, ingest=ingest, verdicts=lambda: 0)


def test_bug2_a_cold_model_is_not_evaluable_and_keeps_learning(market):
    p, ingest, days = market
    b = _cycle(p, ingest, days[0])
    assert b["decision"] == "not_evaluable" and "scored 0 of 60 instruments" in b["reasons"][0]
    first = p.model_store.load(KB)
    _cycle(p, ingest, days[1])
    second = p.model_store.load(KB)
    assert second["brain"] == first["brain"]                    # the champion stays
    assert second["candidate"] != first["candidate"]            # learning goes on, so it can be judged later


def test_bug1_warm_start_teaches_from_backfill_without_alerts(market, memory_db):
    p, ingest, days = market
    for d in days[:45]:
        ingest(d)
    p.clock.set(datetime.combine(days[44], datetime.min.time()) + timedelta(hours=14))
    assert daily_service.warm_start_status(p)["needed"]
    out = daily_service.warm_start(p, 250)
    assert out["instruments_scored"] > 0 and out["last_day"] == days[44].isoformat()
    assert not daily_service.warm_start_status(p)["needed"]
    s = memory_db()
    assert s.query(Alert).count() == 0
    s.close()
    b = _cycle(p, ingest, days[45])
    assert b["drift"]["instruments_scored"] > 0 and b["decision"] != "no_learning"


# ── B. rules ──────────────────────────────────────────────────────────────────
def test_bug3_end_of_day_basis_is_never_a_rule_signal():
    from app.nirikshak_ai.normality import FEATURES
    from app.nirikshak_ai.normality.features import LABELS
    from app.services.case_signals import case_signals
    n = len(FEATURES)
    dd = SimpleNamespace(day=DAY, symbols=["AUBANK"], close=np.array([100.0]), basis=np.array([-0.05]),
                         delivery_pct=np.array([40.0]), volume=np.array([1e6]))
    l1 = SimpleNamespace(symbols=["AUBANK"], peer_z=np.zeros((1, n)), baseline=np.zeros((1, n)))
    assert case_signals(dd, l1) == []
    assert "different timestamps" in LABELS["basis"]


def _deal(client, symbol, side, qty=1000, day=DAY):
    return {"day": day, "symbol": symbol, "client_name": client, "side": side, "quantity": qty, "price": 10.0}


def test_bug4_everyday_traders_are_learned_and_high_scores_need_evidence():
    hft = [_deal("Fast Trading L.L.P.", f"S{i}", side) for i in range(6) for side in ("BUY", "SELL")]
    one = [_deal("ONE STOCK PVT LTD", "S1", side) for side in ("BUY", "SELL")]
    buyer = [_deal("LONG FUND", f"S{i}", "BUY") for i in range(6)]          # many stocks, never round trips
    everyday = everyday_traders(hft + one + buyer)
    assert everyday == {"FAST TRADING LLP"}
    sigs = detect_bulk_deal_roundtrips(hft + one, DAY, everyday)
    assert [s.symbol for s in sigs] == ["S1"] and sigs[0].severity == "medium"          # perfect match, no evidence
    strong = {"illiquid": {"median_turnover_cr": 1.0}, "price moved": {"ret_pct": -12.0}, "ASM": {"surveillance": "ASM"}}
    for word, ctx in strong.items():
        s = detect_bulk_deal_roundtrips(one, DAY, context={"S1": ctx})[0]
        assert s.severity == "high" and word in s.explanation


def _concentrated(share, sell=1.0, **kw):
    """One client buys `share` of the day's volume of a liquid, quiet stock and sells `sell` times that."""
    qty = share * 10_000
    deals = [_deal("BIG LTD", "S1", "BUY", qty), _deal("BIG LTD", "S1", "SELL", qty * sell)]
    ctx = {"S1": {"volume": 10_000, "median_turnover_cr": 500.0, "ret_pct": 0.5}}
    return detect_bulk_deal_roundtrips(deals, DAY, context=ctx, **kw)


def test_concentration_is_extra_evidence_scaled_with_the_share():
    cap = lambda share, **kw: round(_concentrated(share, **kw)[0].score, 3)
    assert cap(0.09) == 0.6                                              # below 10 %: no evidence
    assert (cap(0.10), cap(0.25), cap(0.60)) == (0.65, 0.8, 0.8)         # weak → strong, then flat
    assert _concentrated(0.10)[0].severity == "medium"
    strong = _concentrated(0.60)[0]
    assert strong.severity == "high" and "60% of the day's volume (strong)" in strong.explanation
    assert cap(0.30, sell=0.84) == 0.6 and cap(0.30, sell=0.86) == 0.8   # both legs within 15 %: a real round trip
    assert _concentrated(0.60, everyday={"BIG LTD"}) == []               # everyday traders never count


def test_bulk_alerts_say_when_the_trader_list_is_incomplete():
    assert "Trader list incomplete (4/20 days)" in _concentrated(0.3, trader_days=4)[0].explanation
    assert "incomplete" not in _concentrated(0.3, trader_days=20)[0].explanation


def test_bug4_one_pattern_gets_at_most_30_percent_of_the_list():
    loop = DailyLoop(None, None, None)
    cases = [{"symbol": f"B{i}", "detectors": ["bulk_deal_roundtrip"], "detector_scores": [1.0]} for i in range(30)]
    cases += [{"symbol": "BOTH", "detectors": ["circuit_streak", "bulk_deal_roundtrip"], "detector_scores": [1.0, 0.5]}]
    cases += [{"symbol": f"A{i}", "detectors": [], "detector_scores": []} for i in range(3)]
    kept = [c["symbol"] for c in loop._diverse(cases)]
    assert kept == [f"B{i}" for i in range(6)] + ["A0", "A1", "A2"]


def _promote(db, tmp_path, **case):
    from app.platform.profile import build_platform
    from app.services.eod_alert_service import promote_cases
    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    base = {"symbol": "SBIN", "case_priority": 0.5, "detectors": ["bulk_deal_roundtrip"], "detector_scores": [1.0],
            "explanations": ["x"]}
    promote_cases(db, p, DAY, [{**base, **case}])
    p.job_runner.shutdown()
    return db.query(Alert).one()


def test_bug5_and_11_severity_cap_event_date_and_client_count(db, tmp_path):
    a = _promote(db, tmp_path, detector_days=["2026-12-01"], clients_counts=[20])
    assert a.severity == "high" and a.event_date == date(2026, 12, 1)
    assert a.clients_count == 20 and a.occurrences == 1


def test_bug9_sustained_volume_is_dated_on_the_last_day_of_its_run():
    from app.workers.detection_worker import detect_sustained_volume
    start = datetime(2026, 11, 2, 4, tzinfo=timezone.utc)
    vols = [100] * 18 + [300, 300, 300, 100, 100]
    bars = [{"timestamp": int((start + timedelta(days=i)).timestamp()), "volume": v, "close": 10} for i, v in enumerate(vols)]
    d = detect_sustained_volume("MARUTI", bars, date(2026, 11, 24))
    assert d["event_date"] == date(2026, 11, 22) and d["evidence"]["event_date"] == "2026-11-22"


def _history(hit_days, n=10):
    out, close = [], 100.0
    for i in range(n):
        ret = 5.0 if i in hit_days else 0.5
        close *= 1 + ret / 100
        out.append({"day": DAY + timedelta(days=i), "ret_pct": ret, "close": close, "high": close if i in hit_days else close * 1.02})
    return out


@pytest.mark.parametrize("hits, fires", [((3, 5, 9), True), ((3, 5, 8), True), ((3, 5, 7), False)])
def test_bug10_circuit_streak_only_while_it_is_fresh(hits, fires):
    s = detect_circuit_streak("X", _history(hits), 1.0, 0.0)
    assert bool(s) == fires
    if s:
        assert s.day == DAY + timedelta(days=hits[-1])


# ── C. scans and data ─────────────────────────────────────────────────────────
@pytest.fixture
def scan(db, monkeypatch):
    import app.detection.fyers_adapters as fa
    monkeypatch.setattr(scan_service, "_get_adapter", lambda: SimpleNamespace(get_quotes_normalized=lambda s: []))
    monkeypatch.setattr(scan_service.time, "sleep", lambda s: None)
    monkeypatch.setattr(fa, "run_derivative_detectors", lambda *a, stats=None, **k: stats.update(basis_checks=2) or [])
    for s in ("SBIN", "TCS"):
        _instrument(db, s)

    def run(results):
        monkeypatch.setattr(scan_service, "run_detection_for_symbol", lambda sym, *a, **k: results[sym])
        return scan_service._run_scan(db, [("SBIN", "EQUITY"), ("TCS", "EQUITY")])
    return run


@pytest.mark.parametrize("tcs, status, failed", [("history fetch failed: limit", "degraded", 1), (None, "ok", 0)])
def test_bug6_a_partial_scan_is_degraded(scan, db, tcs, status, failed):
    out = scan({"SBIN": ([], None), "TCS": ([], tcs)})
    run = db.query(ScanRun).one()
    assert (out["status"], run.status, run.symbols_failed) == (status, status, failed)
    assert run.basis_checks == 2                                      # bug 8: how many futures checks really ran


def test_bug6_a_scan_where_everything_failed_is_failed(scan, db):
    scan({s: ([], "unexpected error: circuit open") for s in ("SBIN", "TCS")})
    run = db.query(ScanRun).one()
    assert run.status == "failed" and run.symbols_scanned == 0 and run.symbols_failed == 2 and "2 of 2" in run.error_summary


def test_bug14_only_real_changes_count_as_updated_and_inputs_are_stored(scan, db):
    candles = [{"timestamp": 1, "close": 10.0, "volume": 5}]
    det = lambda score: {"pattern_type": "volume_spike", "severity": "high", "score": score, "event_date": DAY,
                         "explanation": f"score {score}", "market_data": {"quote": {"ltp": 10.0}, "candles": candles}}
    first = scan({"SBIN": ([det(0.6)], None), "TCS": ([det(0.2)], None)})              # TCS is below the alert tier
    assert (first["alerts_created"], first["alerts_updated"]) == (1, 0)
    again = scan({"SBIN": ([det(0.6)], None), "TCS": ([], None)})
    assert (again["alerts_created"], again["alerts_updated"]) == (0, 0)
    better = scan({"SBIN": ([det(0.9)], None), "TCS": ([], None)})
    assert better["alerts_updated"] == 1
    a = db.query(Alert).one()
    assert a.explanation == "[TIER 3] score 0.9"                                       # bug 13: the label survives
    stored = db.query(AlertMarketData).filter_by(alert_id=a.id).all()
    assert len(stored) == 2 and stored[0].payload["candles"] == candles and stored[0].payload["quote"] == {"ltp": 10.0}


def test_bug6_fyers_rate_limits_are_retried_before_failing(monkeypatch):
    import data.ingest.fyers_stream as fs
    waits, limited = [], {"s": "error", "message": "You've reached the Standard plan limit of 5 requests/second."}
    monkeypatch.setattr(fs.time, "sleep", waits.append)
    answers = [limited, limited, {"s": "ok", "d": []}]
    a = fs.FyersMarketDataAdapter(auth_manager=object())
    monkeypatch.setattr(a, "_get_client", lambda: SimpleNamespace(quotes=lambda kw: answers.pop(0)))
    assert a._call("quotes", symbols="X")["s"] == "ok"
    assert waits == [1, 2] and a._circuit_breaker.consecutive_failures == 0
    assert fs._rate_limit_waits({"s": "error", "message": "limit of 200 requests/minute"})[0] >= 15
    assert fs._rate_limit_waits({"s": "error", "message": "invalid symbol"}) == ()


def test_bug7_a_stale_file_fails_its_gate_and_is_fetched_again(tmp_path):
    from app.ingest.backfill import run_backfill
    from app.ingest.state import IngestState
    from app.platform.clock import FixedClock
    from app.platform.profile import build_platform
    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    p.clock = FixedClock(datetime(2026, 11, 30, 14, 30))                 # Monday, 20:00 IST
    head = "Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price,Remarks\n"

    class Fetcher:
        day, calls = "27-NOV-2026", 0

        def fetch(self, source, day):
            if source.name == "bulk_deals":
                self.calls += 1
                return (head + f"{self.day},SBIN,State Bank,A LTD,BUY,10,5.0,-\n").encode()
            return None
    f, d = Fetcher(), date(2026, 11, 30)
    run_backfill(p, d, d, sources=["bulk_deals"], fetcher=f)
    state = IngestState(p.data_dir)
    assert state.stale_sources(d) == ["bulk_deals"] and not state.gate(d, "bulk_deals")["passed"]
    f.day = "30-NOV-2026"                                               # NSE published the right file later
    run_backfill(p, d, d, sources=["bulk_deals"], fetcher=f)
    assert f.calls == 2 and state.stale_sources(d) == [] and p.market_store.dates("bulk_deals") == [d]
    p.job_runner.shutdown()


def test_bug7_dated_files_are_checked_for_their_trade_date():
    from app.ingest.sources import StaleFile, parse_cm
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "TradDt,TckrSymb\n2026-12-01,SBIN\n")
    with pytest.raises(StaleFile, match="2026-12-01, expected 2026-12-02"):
        parse_cm(buf.getvalue(), DAY)


class _Adapter:
    def __init__(self, fut=26100.0):
        self.fut, self.asked = fut, []

    def get_option_chain(self, sym, strike_count):
        return {"raw": {"expiryData": [{"date": "08-12-2026"}], "optionsChain": [
            {"strike_price": -1, "ltp": 25900.0}] + [{"strike_price": 25800 + 50 * i, "option_type": t, "oi": 10, "ltp": 5}
                                                     for i in range(5) for t in ("CE", "PE")]}}

    def get_quotes_normalized(self, syms):
        self.asked.append(syms)
        return [{"symbol": syms[0], "ltp": 25000.0}, {"symbol": syms[1], "ltp": self.fut}]


@pytest.mark.parametrize("now, checks", [(datetime(2026, 12, 2, 11, 0), 3), (datetime(2026, 12, 2, 15, 20), 0)])
def test_bug8_futures_check_uses_the_real_contract_and_simultaneous_quotes(db, monkeypatch, now, checks):
    import app.detection.fyers_adapters as fa

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(fa, "datetime", Clock)
    monkeypatch.setattr(fa.time, "sleep", lambda s: None)
    a, stats = _Adapter(), {}
    dets = fa.run_derivative_detectors(a, db, stats=stats)
    assert stats.get("basis_checks", 0) == checks                       # none once the cash market is in its auction
    basis = [d for d in dets if d["pattern_type"] == "basis_distortion"]
    assert len(basis) == checks
    if checks:
        assert a.asked[0] == ["NSE:NIFTY50-INDEX", "NSE:NIFTY26DECFUT"]   # one call, monthly contract
        assert "26,100.00" in basis[0]["explanation"] and "2026-12-29" in basis[0]["explanation"]      # bug 12
        assert basis[0]["market_data"]["quotes"][1]["ltp"] == 26100.0


def test_bug15_special_sessions_never_enter_a_baseline(tmp_path):
    from app.ingest.quality import learnable_days
    from app.ingest.state import IngestState
    from app.workers import detection_worker as w
    st = IngestState(tmp_path)
    for d in (date(2025, 10, 20), date(2025, 10, 21)):                  # 21 October 2025: one-hour Muhurat session
        for s in ("cm_bhavcopy", "delivery"):
            st.record_gate(d, s, True, 1, [])
    assert learnable_days(st, date(2025, 10, 1), date(2025, 10, 31)) == [date(2025, 10, 20)]
    bars = [{"timestamp": int(datetime(2026, 10, 12, 4, tzinfo=timezone.utc).timestamp()) + 86400 * i,
             "open": 100, "close": 100 + i % 2, "volume": 1 if i == 27 else 1000} for i in range(33)]      # i = 27: 8 November
    bars[-1]["volume"] = 5000
    ad = SimpleNamespace(get_history=lambda *a, **k: bars)
    dets, _ = w.run_detection_for_symbol("SBIN", "NSE:SBIN-EQ", ad, "EQUITY", cached_quote={"ltp": 100})
    spike = next(d for d in dets if d["pattern_type"] == "volume_spike")
    assert spike["evidence"]["baseline_avg_volume"] == 1000
    assert spike["market_data"]["candles"] == bars                      # D15: the exact candles


# ── D. explanations, records, tags ────────────────────────────────────────────
def test_bug11_explanation_lists_every_client_with_its_share():
    deals = [_deal(c, "S1", side, q) for c, q in (("ALPHA LTD", 1000), ("BETA LTD", 500)) for side in ("BUY", "SELL")]
    s = detect_bulk_deal_roundtrips(deals, DAY, context={"S1": {"volume": 10_000}})[0]
    assert s.evidence["clients_count"] == 2
    assert "ALPHA LTD (10.0% of the day's volume)" in s.explanation and "BETA LTD (5.0%" in s.explanation


def test_bug16_shadow_log_is_gone():
    with pytest.raises(ImportError):
        import app.services.shadow_service  # noqa: F401


def test_bug17_and_old_rows_are_corrected_once(db, tmp_path, monkeypatch):
    import app.db.session as session_mod
    from app.platform.profile import build_platform
    from app.services import audit_fix_service as fix
    monkeypatch.setattr(session_mod, "_MIGRATION_AUDIT_LOG", tmp_path / "audit.log")
    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    p.market_store.write("cm_bhavcopy", DAY, pd.DataFrame({"symbol": ["MARUTI"], "volume": [1000]}))
    maruti = _instrument(db, "MARUTI", source="synthetic_demo")
    _instrument(db, "NOTREAL", source="synthetic_demo")
    idx = _instrument(db, "BANKNIFTY", InstrumentType.INDEX, "synthetic_demo")
    fut = _instrument(db, "BANKNIFTY", InstrumentType.FUTURE, "synthetic_demo")
    when = datetime(2026, 11, 27, 4)
    create_or_update_alert(db, maruti, "sustained_volume", 0.5, "medium", [], when, when,
                           "Sessions: ['2026-11-19', '2026-11-20', '2026-11-23'].", event_date=date(2026, 11, 27))
    create_or_update_alert(db, fut, "circuit_streak", 0.9, "critical", [], when, when, "x", event_date=DAY, source="eod_daily")
    out = fix.run(db, p)
    assert out["instruments"] == {"retagged": 2, "merged": 1, "left_as_demo": ["NOTREAL"]}
    a = db.query(Alert).filter_by(pattern_type="sustained_volume").one()
    assert a.event_date == date(2026, 11, 23)
    c = db.query(Alert).filter_by(pattern_type="circuit_streak").one()
    assert c.severity == "high" and c.instrument_id == idx.id
    notes = db.query(AlertStatusEvent).count()
    assert notes == 2                                                   # every change is in the alert's history
    again = fix.run(db, p)
    assert again["alerts"] == {} and again["event_dates"] == [] and db.query(AlertStatusEvent).count() == notes
    p.job_runner.shutdown()


def test_end_of_day_alerts_are_not_demo_data():
    from app.nirikshak_ai.schema import is_demo_source
    assert not is_demo_source("eod_daily") and is_demo_source("synthetic_demo")


# ── E. coverage ───────────────────────────────────────────────────────────────
def test_start_with_windows_and_scheduler_are_off_by_default(monkeypatch):
    import winreg
    import app.scheduler as sched
    from desktop import autostart
    from desktop.app import maybe_autostart
    from desktop.settings import Settings
    s = Settings()
    assert not s.start_with_windows and not s.auto_start_scheduler
    started = []
    monkeypatch.setattr(sched, "start_scheduler", lambda **k: started.append(k))
    assert not maybe_autostart(Settings(auto_start_scheduler=True, mode="demo")) and started == []
    assert maybe_autostart(Settings(auto_start_scheduler=True, mode="live")) and len(started) == 1
    key = r"Software\NirikshakPytest"
    try:
        autostart.set_enabled(True, key)
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            assert winreg.QueryValueEx(k, autostart.NAME)[0] == autostart.command()
        autostart.set_enabled(False, key)
        autostart.set_enabled(False, key)                               # already off: no error
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k, pytest.raises(FileNotFoundError):
            winreg.QueryValueEx(k, autostart.NAME)
    finally:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
