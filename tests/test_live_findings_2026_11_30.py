"""Fixes from the 2026-11-30 live test: quotes, baselines, legacy ML score, session dates, live guard, detector
list, last fetch, last test run, market data folder + replay adoption."""
import hashlib
import io
import json
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Alert, Base, DetectorCandidate, Instrument, InstrumentType

FIXTURES = Path(__file__).parent / "fixtures" / "fyers"


@pytest.fixture
def db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def test_fyers_quotes_parse_volume_and_ohlc_from_recorded_response():
    from data.ingest.fyers_stream import normalize_quotes
    raw = json.loads((FIXTURES / "quotes_2026-11-30.json").read_text(encoding="utf-8"))
    q = {x["symbol"]: x for x in normalize_quotes([{**i["v"], "symbol": i["n"]} for i in raw["d"]])}
    rel = q["NSE:RELIANCE-EQ"]
    assert rel["volume"] == 2375739 and rel["ltp"] == 1382.8 and rel["open_price"] == 1389
    assert rel["high_price"] == 1389 and rel["low_price"] == 1373.7 and rel["prev_close"] == 1382.6
    assert q["NSE:NIFTY50-INDEX"]["volume"] == 0 and q["NSE:NIFTY50-INDEX"]["ltp"] == 25854.9   # an index has no volume


def test_legacy_ml_score_is_never_shown(db):
    from app.services.alerts_service import alert_to_out
    inst = Instrument(id=str(uuid.uuid4()), symbol="RELIANCE", exchange="NSE", instrument_type=InstrumentType.EQUITY)
    db.add(inst); db.commit()
    now = datetime(2026, 11, 30, 5)
    a = Alert(instrument_id=inst.id, pattern_type="volume_spike", severity="high", score=0.7, accounts_involved=[],
              window_start=now, window_end=now, event_date=now.date(), explanation="x", status="open",
              escalated_to_sebi=False, source="live_fyers", detected_at=now, ml_anomaly_score=1.0,
              score_method="heuristic+if")
    db.add(a); db.commit()
    out = alert_to_out(a)
    assert out.ml_anomaly_score is None and out.score_method == "rule_only" and out.legacy_ml_score
    from desktop.views.alerts import _prepare
    assert _prepare(out.model_dump(mode="json"))["ml_label"] == "— (removed legacy model)"


def test_sustained_volume_explanation_shows_real_session_dates():
    from app.workers.detection_worker import MIN_HISTORY_DAYS, detect_sustained_volume
    ist = timezone(timedelta(hours=5, minutes=30))
    days = [date(2026, 10, 1) + timedelta(days=i) for i in range(MIN_HISTORY_DAYS + 3)]
    bars = [{"timestamp": int(datetime(d.year, d.month, d.day, 12, tzinfo=ist).timestamp()),
             "volume": 1000 if i < MIN_HISTORY_DAYS else 5000} for i, d in enumerate(days)]
    d = detect_sustained_volume("RELIANCE", bars, days[-1])
    assert d is not None and "'?'" not in d["explanation"]
    assert all(x.isoformat() in d["explanation"] for x in days[-3:])


def test_live_guard_blocks_synthetic_symbols_in_live_mode(db, monkeypatch):
    from app.alerts.manager import create_or_update_alert
    from app.services import live_guard, threshold_service as ts
    fake = Instrument(id=str(uuid.uuid4()), symbol="TINYPUMP", exchange="NSE", instrument_type=InstrumentType.EQUITY)
    real = Instrument(id=str(uuid.uuid4()), symbol="RELIANCE", exchange="NSE", instrument_type=InstrumentType.EQUITY)
    db.add_all([fake, real]); db.commit()
    st = datetime(2026, 11, 30, 5)
    args = ("volume_spike", 0.7, "high", [], st, st + timedelta(hours=1), "x")
    monkeypatch.setenv("SENTINEL_MODE", "live")
    assert not live_guard.allowed("TINYPUMP") and not live_guard.allowed("NOTAREALSCRIP") and live_guard.allowed("RELIANCE")
    assert create_or_update_alert(db, fake, *args, event_date=st.date()) == (None, "refused_synthetic")
    nm = [{"pattern_type": "pump_lifecycle", "threshold_name": "pump_markup_return_z_sum", "value": 3.8,
           "threshold_value": 4.0, "event_date": st.date(), "symbol": "TINYPUMP", "segment": "thin|equity"}]
    assert ts.log_symbol_near_misses(db, nm, source="eod") == 0
    a, action = create_or_update_alert(db, real, *args, event_date=st.date())
    assert action == "created"
    monkeypatch.setenv("SENTINEL_MODE", "demo")
    assert ts.log_symbol_near_misses(db, nm, source="eod") == 1                # demo mode keeps working


def test_legacy_import_drops_demo_symbol_rows(tmp_path):
    from desktop.legacy_import import import_legacy_db
    src = tmp_path / "sentinel_dev.db"
    eng = create_engine(f"sqlite:///{src}")
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    s.add_all([DetectorCandidate(symbol=sym, pattern_type="p", threshold_name="t", segment="x", value=1.0,
                                 threshold_value=2.0, event_date=date(2026, 11, 29), evidence={}, source="eod")
               for sym in ("TINYPUMP", "RELIANCE")])
    s.commit(); s.close(); eng.dispose()
    before = hashlib.sha256(src.read_bytes()).hexdigest()
    import_legacy_db(src, tmp_path / "out.db")
    out = sessionmaker(bind=create_engine(f"sqlite:///{tmp_path / 'out.db'}"))()
    assert [c.symbol for c in out.query(DetectorCandidate).all()] == ["RELIANCE"]
    assert hashlib.sha256(src.read_bytes()).hexdigest() == before                # source untouched


def test_all_eleven_detectors_listed_with_status():
    from app.services.system_service import detector_status
    st = detector_status()
    kinds = {d["id"]: d["data_availability"] for d in st["detectors"]}
    assert st["total_detectors"] == 11 == len(kinds)
    assert sum(v == "EOD" for v in kinds.values()) == 5 and sum(v == "NOT_ACTIVE" for v in kinds.values()) == 3
    assert st["active_detectors"] == 8 and "8 of 11" in st["honest_summary"] and "of 6" not in st["honest_summary"]


def test_fyers_last_fetch_from_latest_ok_scan(memory_db):
    from app.db.models import ScanRun
    from app.services.system_service import _last_ok_scan_ts
    db = memory_db()
    t = datetime(2026, 11, 30, 5, 30)
    db.add(ScanRun(started_at=t, finished_at=t, mode="live", status="ok", symbols_scanned=25, symbols_failed=0,
                   detections=0, alerts_created=0, alerts_updated=0))
    db.commit(); db.close()
    assert _last_ok_scan_ts() == t.replace(tzinfo=timezone.utc).timestamp()


def test_last_test_run_comes_from_status_md(tmp_path):
    from app.services.system_service import engineering_health
    p = tmp_path / "STATUS.md"
    p.write_text("> **Generated:** 2026-11-30 10:00 IST (x)  \n> **Suite command:** `pytest tests/`  \n"
                 "> **Result (last run):** `900 passed, 1 failed, 2 skipped in 250.5s (0:04:10)`\n", encoding="utf-8")
    h = engineering_health(p)
    assert h["status"] == "recorded" and h["recorded_at"].startswith("2026-11-30")
    assert h["runs"]["pytest"]["passed"] == 900 and h["runs"]["pytest"]["failed"] == 1
    assert engineering_health(tmp_path / "missing.md")["status"] == "no_test_run_recorded"


def _cm_day(ms, raw_dir, d, rows):
    ms.write("cm_bhavcopy", d, pd.DataFrame(rows))
    csv = "TckrSymb,TtlTradgVol,TtlNbOfTxsExctd\n" + "".join(f"{r['symbol']},{r['volume']},{r['trades']}\n" for r in rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("bhav.csv", csv)
    (raw_dir / f"{d.isoformat()}.zip").write_bytes(buf.getvalue())


def test_instrument_baselines_from_backfilled_cm_data(db):
    from app.platform.profile import get_platform
    from app.services import baseline_service
    p = get_platform()
    raw = p.data_dir / "raw" / "cm_bhavcopy"
    raw.mkdir(parents=True, exist_ok=True)
    for i in range(3):
        _cm_day(p.market_store, raw, date(2026, 11, 25) + timedelta(days=i),
                [{"symbol": "RELIANCE", "volume": 1000 * (i + 1), "turnover": 1e6, "trades": 10 * (i + 1)}])
    inst = Instrument(id=str(uuid.uuid4()), symbol="RELIANCE", exchange="NSE", instrument_type=InstrumentType.EQUITY)
    idx = Instrument(id=str(uuid.uuid4()), symbol="NIFTY50", exchange="NSE", instrument_type=InstrumentType.INDEX)
    db.add_all([inst, idx]); db.commit()
    assert baseline_service.refresh_if_missing(db, p)["instruments_updated"] == 1
    assert inst.avg_daily_volume_30d == 2000 and inst.avg_order_size_30d == 100 and inst.avg_daily_turnover_30d == 1e6
    assert idx.avg_daily_volume_30d is None                 # no CM rows: stays unknown, never 0


def test_market_dir_default_and_replay_adoption(tmp_path, monkeypatch):
    from app.ingest.state import IngestState
    from app.platform.adapters.laptop.sqlite_stores import SQLiteModelStore
    from app.services import adopt_service
    import desktop.settings as ds
    replay, app_ai = tmp_path / "backfill", tmp_path / "appdata" / "ai"
    (replay / "market" / "cm_bhavcopy").mkdir(parents=True)
    monkeypatch.setattr(ds, "BACKFILL_DIR", replay)
    s = ds.Settings(db_path=str(tmp_path / "appdata" / "nirikshak.db"))
    assert ds.market_dir(s) == replay and ds.ai_dir(s) == app_ai
    assert ds.market_dir(ds.Settings(db_path=s.db_path, market_data_dir=str(tmp_path / "x"))) == tmp_path / "x"
    SQLiteModelStore(str(replay / "ai_stores.db")).save("kb", {"brain": {"w": 1}})
    IngestState(replay).record_gate(date(2026, 11, 27), "cm_bhavcopy", True, 10, [])
    (replay / "replay").mkdir()
    (replay / "replay" / "briefings.jsonl").write_text(json.dumps({"day": "2026-11-26"}) + "\n", encoding="utf-8")
    st = adopt_service.status(replay, app_ai)
    assert st["offer"] and st["partial"]                                        # unfinished: offered, labelled partial
    with open(replay / "replay" / "briefings.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"day": "2026-11-27"}) + "\n")
    (replay / "market" / "residuals" / "date=2026-11-27").mkdir(parents=True)
    st = adopt_service.status(replay, app_ai)
    assert st["offer"] and st["replay_finished"] and not st["partial"]
    before = hashlib.sha256((replay / "ai_stores.db").read_bytes()).hexdigest()
    out = adopt_service.adopt(replay, app_ai)
    assert out["model_versions"] == 1 and out["copied_days"] == {"residuals": 1}
    assert SQLiteModelStore(str(app_ai / "ai_stores.db")).load("kb") == {"brain": {"w": 1}}
    assert hashlib.sha256((replay / "ai_stores.db").read_bytes()).hexdigest() == before    # replay untouched
    assert not adopt_service.status(replay, app_ai)["offer"]
    with pytest.raises(ValueError):
        adopt_service.adopt(replay, app_ai)
