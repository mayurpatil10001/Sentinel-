"""Daily Case List (top K) → eod_daily alerts; their verdicts count for EOD threshold precision; source filter."""
from datetime import date

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Alert, Base, Instrument
from app.services import ai_service, eod_alert_service, threshold_service as ts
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


def _platform(symbols, vol=2e6):
    from app.platform.profile import get_platform
    p = get_platform()
    for k, d in enumerate(pd.bdate_range("2025-05-26", DAY)):
        day = d.date()
        p.market_store.write("cm_bhavcopy", day, pd.DataFrame({"symbol": symbols, "close": 10.0, "high": 10.5,
                                                               "low": 9.5, "turnover": 1e7}))
        p.market_store.write("residuals", day, pd.DataFrame({"symbol": symbols, "log_volume": np.log(vol)}))
    return p


def _case(sym, detectors=(), scores=(), prio=0.6):
    return {"symbol": sym, "case_priority": prio, "priority_breakdown": {"detector": 0.3, "anomaly": 0.3},
            "anomaly_score": 0.97, "anomaly_z": 4.2, "detectors": list(detectors), "detector_scores": list(scores),
            "explanations": [f"{d} fired on {sym}." for d in detectors], "top_features": ["log_volume"],
            "score_source": "joint", "driver": "log_volume"}


def test_top_k_cases_become_eod_daily_alerts_with_breakdown_and_dedup(db):
    p = _platform(["AAA", "BBB", "CCC"])
    cases = [_case("AAA", ["volume_delivery_divergence"], [0.7], 0.8), _case("BBB", (), (), 0.7),
             _case("CCC", ["circuit_streak"], [0.3], 0.5)]           # 0.3 is below tier 1: stays a signal
    out = eod_alert_service.promote_cases(db, p, DAY, cases)
    assert out == {"created": 2, "updated": 0, "deduplicated": 0, "suppressed": 1, "out_of_scope": 0, "cases": 3}
    alerts = {a.pattern_type: a for a in db.query(Alert).all()}
    assert set(alerts) == {"volume_delivery_divergence", "l3_anomaly"}
    a = alerts["volume_delivery_divergence"]
    assert a.source == "eod_daily" and a.event_date == DAY and a.score == 0.7
    assert "Daily Case List rank 1 of 3" in a.explanation and "L3 winning channel: joint" in a.explanation
    assert "detector 50% · anomaly 50%" in a.explanation
    inst = db.query(Instrument).filter_by(symbol="AAA").one()
    assert inst.source == "eod_daily" and inst.avg_daily_volume_30d == pytest.approx(2e6)
    again = eod_alert_service.promote_cases(db, p, DAY, cases)                  # same day again: dedup
    assert again["created"] == 0 and db.query(Alert).count() == 2


def test_eod_daily_verdicts_count_for_threshold_precision(db):
    syms = [f"S{i}" for i in range(20)]
    p = _platform(syms)
    eod_alert_service.promote_cases(db, p, DAY, [_case(s, ["volume_delivery_divergence"], [0.6]) for s in syms])
    seg = ts.segment_of(db.query(Instrument).filter_by(symbol="S0").one())
    assert seg == "mid|equity"                      # = the near-miss segment of the same scrip (median volume)
    for i, a in enumerate(db.query(Alert).all()):
        vs.record_verdict(db, a.id, "confirmed_manipulation" if i == 0 else "false_positive", "analyst", f"r{i % 3}")
    ev = ts.unit_evidence(db, "vdd_volume_z", seg)
    assert ev["confirmed"] + ev["false_positive"] == 20
    prop = ts.pending(db)
    assert len(prop) == 1 and prop[0].payload["effect"] == "stricter" and prop[0].payload["new"] > 3.0


def test_review_queue_filters_by_source(db):
    p = _platform(["AAA"])
    eod_alert_service.promote_cases(db, p, DAY, [_case("AAA", ["volume_delivery_divergence"], [0.7])])
    from datetime import datetime, timedelta
    from app.alerts.manager import create_or_update_alert
    from app.db.models import InstrumentType
    other = Instrument(symbol="LIVE1", exchange="NSE", instrument_type=InstrumentType.EQUITY, avg_daily_volume_30d=5e6)
    db.add(other); db.commit()
    st = datetime(2025, 6, 3, 5)
    create_or_update_alert(db, other, "volume_spike", 0.7, "high", [], st, st + timedelta(hours=1), "x",
                           event_date=date(2025, 6, 3), source="live_fyers")
    q = ai_service.review_queue(db)
    assert q["sources"] == ["eod_daily", "live_fyers"] and len(q["rows"]) == 2
    only = ai_service.review_queue(db, source="eod_daily")
    assert [r["symbol"] for r in only["rows"]] == ["AAA"]
