"""Near-misses from the end-of-day and derivative detectors; "<=" thresholds; Review Queue order toggle."""
import uuid
from datetime import date, datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, DetectorCandidate, Instrument, InstrumentType
from app.detection import near_miss
from app.detection import threshold_registry as registry
from app.detection.basis_distortion import BASIS_DEVIATION_THRESHOLD, detect_basis_distortion
from app.detection.oi_manipulation import OI_CONCENTRATION_THRESHOLD, OI_IV_DECOUPLING_THRESHOLD, detect_oi_concentration
from app.detection.option_pinning import PIN_DISTANCE_THRESHOLD, detect_option_pinning
from app.detection.volume_delivery_divergence import detect_volume_delivery_divergence
from app.nirikshak_ai import thresholds as th
from app.services import ai_service, threshold_service as ts
from app.services import verdict_service as vs

DAY = date(2025, 6, 2)


@pytest.fixture
def db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()
    ai_service.reset_cache()
    registry.set_adapted({})


def test_registry_base_values_equal_the_old_constants():
    assert registry.base("basis_deviation_threshold") == BASIS_DEVIATION_THRESHOLD
    assert registry.base("oi_concentration_threshold") == OI_CONCENTRATION_THRESHOLD
    assert registry.base("oi_iv_decoupling_threshold") == OI_IV_DECOUPLING_THRESHOLD
    assert registry.base("pin_distance_threshold") == PIN_DISTANCE_THRESHOLD
    for pattern, name in registry.ADAPTABLE.items():
        e = registry.get_entry(name)
        assert e["min"] < e["value"] < e["max"], name


def test_eod_detector_near_miss_only_while_capturing_and_detection_unchanged():
    rows = [{"symbol": "AAA", "day": DAY, "log_volume_pz": 2.4, "delivery_pct_pz": -3.0, "segment": "mid|equity"},
            {"symbol": "BBB", "day": DAY, "log_volume_pz": 1.0, "delivery_pct_pz": -3.0},      # below 70 %
            {"symbol": "CCC", "day": DAY, "log_volume_pz": 3.5, "delivery_pct_pz": -3.0}]      # fires
    plain = detect_volume_delivery_divergence(rows)
    with near_miss.capture() as buf:
        captured = detect_volume_delivery_divergence(rows)
    assert [s.symbol for s in plain] == [s.symbol for s in captured] == ["CCC"]
    assert [(b["symbol"], b["threshold_name"], b["segment"]) for b in buf] == [("AAA", "vdd_volume_z", "mid|equity")]


def test_derivative_near_misses_and_pinning_is_an_at_most_threshold():
    snap = datetime(2025, 6, 24, 9, 30)
    with near_miss.capture() as buf:
        assert detect_basis_distortion("NIFTY50", "NSE", 100.0, 100.0 * (1 + 0.004) + 0.0, date(2025, 6, 26), snap) is None
        chain = pd.DataFrame({"strike": [99.0, 100.0, 101.0], "option_type": ["CE", "CE", "CE"],
                              "oi": [10_000, 900_000, 10_000]})
        assert detect_option_pinning(chain, "NIFTY50", "NSE", 100.6, date(2025, 6, 25), snap) is None
    kinds = {b["threshold_name"]: b for b in buf}
    assert "pin_distance_threshold" in kinds and kinds["pin_distance_threshold"]["value"] == pytest.approx(0.6 / 100.6)
    near_miss_ok = {b["threshold_name"] for b in buf}
    assert near_miss_ok <= {"basis_deviation_threshold", "pin_distance_threshold"}


def test_at_most_threshold_proposals_move_the_right_way():
    e, c = registry.get_entry("pin_distance_threshold"), vs.config()["thresholds"]
    stricter = th.propose(0.005, e, 1, 19, 0, 0, c)
    assert stricter["effect"] == "stricter" and stricter["new"] < 0.005
    looser = th.propose(0.005, e, 10, 5, 3, 5, c)
    assert looser["effect"] == "looser" and looser["new"] > 0.005
    ge = th.propose(3.0, registry.get_entry("vdd_volume_z"), 10, 5, 3, 5, c)
    assert ge["effect"] == "looser" and ge["new"] < 3.0


def test_adapted_derivative_threshold_applies_per_segment():
    chain = pd.DataFrame({"expiry": ["2025-06-26"] * 3, "option_type": ["CE"] * 3, "strike": [99.0, 100.0, 101.0],
                          "oi": [33_000, 34_000, 33_000], "underlying_value": [100.0] * 3})   # top strike 34 % < 35 %
    snap = datetime(2025, 6, 24, 9, 30)
    base = registry.base("oi_concentration_threshold")
    with near_miss.capture() as buf:
        assert detect_oi_concentration(chain, "NIFTY50", "NSE", snap) == []
    assert any(b["threshold_name"] == "oi_concentration_threshold" for b in buf)
    registry.set_adapted({("oi_concentration_threshold", "liquid|index"): base * 0.9})
    with registry.segment_context("liquid|index"):
        assert detect_oi_concentration(chain, "NIFTY50", "NSE", snap) != []         # looser in that segment only
    assert detect_oi_concentration(chain, "NIFTY50", "NSE", snap) == []


def test_symbol_near_misses_without_instrument_row_reach_the_sampler(db):
    with near_miss.capture() as buf:
        detect_volume_delivery_divergence([{"symbol": "EODONLY", "day": DAY, "log_volume_pz": 2.5,
                                            "delivery_pct_pz": -2.5, "segment": "thin|equity"}])
    assert ts.log_symbol_near_misses(db, buf, source="eod") == 1
    assert ts.log_symbol_near_misses(db, buf, source="eod") == 0            # once per symbol / threshold / day
    c = db.query(DetectorCandidate).one()
    assert c.instrument_id is None and c.symbol == "EODONLY" and c.source == "eod" and c.segment == "thin|equity"
    rows = ts.sample_rows(db, 20)
    assert rows[0]["symbol"] == "EODONLY" and rows[0]["source"] == "eod"
    for i in range(3):
        with near_miss.capture() as b2:
            detect_volume_delivery_divergence([{"symbol": f"E{i}", "day": DAY, "log_volume_pz": 2.5,
                                                "delivery_pct_pz": -2.5, "segment": "thin|equity"}])
        ts.log_symbol_near_misses(db, b2, source="eod")
    for r in ts.sample_rows(db, 20):
        ts.review_candidate(db, r["id"], "confirmed_manipulation", "asha")
    # 4 confirmed near-misses but only 4 reviewed samples: the 20-sample floor holds
    assert ts.pending(db) == []


def test_old_candidate_table_is_migrated_by_copy(tmp_path):
    from app.db.session import _migrate_detector_candidates
    eng = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE instruments (id VARCHAR(36) PRIMARY KEY, symbol VARCHAR(64), exchange VARCHAR(16))"))
        c.execute(text("INSERT INTO instruments VALUES ('i1', 'RELIANCE', 'NSE')"))
        c.execute(text("""CREATE TABLE detector_candidates (id VARCHAR(36) PRIMARY KEY, instrument_id VARCHAR(36) NOT NULL,
            pattern_type VARCHAR(64) NOT NULL, threshold_name VARCHAR(64) NOT NULL, segment VARCHAR(64) NOT NULL,
            value FLOAT NOT NULL, threshold_value FLOAT NOT NULL, event_date DATE NOT NULL, evidence JSON NOT NULL,
            source VARCHAR(32) NOT NULL, created_at DATETIME NOT NULL, review_label VARCHAR(32), reviewer VARCHAR(128),
            review_notes VARCHAR(4096), reviewed_at DATETIME,
            CONSTRAINT uq_candidate_day UNIQUE (instrument_id, threshold_name, event_date))"""))
        c.execute(text("CREATE INDEX ix_detector_candidates_instrument_id ON detector_candidates (instrument_id)"))
        c.execute(text("INSERT INTO detector_candidates VALUES ('c1','i1','volume_spike','volume_spike_medium_x',"
                       "'mid|equity',2.5,3.0,'2025-06-02','{}','live_fyers','2025-06-02 10:00:00','false_positive',"
                       "'asha','',NULL)"))
    _migrate_detector_candidates(eng)
    cols = {c["name"]: c for c in inspect(eng).get_columns("detector_candidates")}
    assert "symbol" in cols and cols["instrument_id"]["nullable"]
    with eng.connect() as c:
        row = c.execute(text("SELECT id, symbol, review_label FROM detector_candidates")).one()
        tables = inspect(eng).get_table_names()
    assert tuple(row) == ("c1", "RELIANCE", "false_positive") and "detector_candidates_pre_symbol" not in tables
    _migrate_detector_candidates(eng)                     # idempotent


def test_review_queue_order_toggle(db):
    from app.alerts.manager import create_or_update_alert
    for i, (score, sev) in enumerate([(0.5, "medium"), (0.9, "critical"), (0.7, "high")]):
        inst = Instrument(id=str(uuid.uuid4()), symbol=f"Q{i}", exchange="NSE", instrument_type=InstrumentType.EQUITY,
                          avg_daily_volume_30d=5e6)
        db.add(inst); db.commit()
        d = DAY + timedelta(days=i)
        st = datetime(d.year, d.month, d.day, 5)
        create_or_update_alert(db, inst, "coordinated_pump", score, sev, [], st, st + timedelta(hours=1), "x",
                               event_date=d, source="synthetic_demo")
    urgent = ai_service.review_queue(db, order="urgent")
    assert [r["symbol"] for r in urgent["rows"]] == ["Q1", "Q2", "Q0"] and urgent["order"] == "urgent"
    unc = ai_service.review_queue(db)
    assert unc["order"] == "uncertain" and len(unc["rows"]) == 3
    with pytest.raises(ValueError):
        ai_service.review_queue(db, order="newest")
