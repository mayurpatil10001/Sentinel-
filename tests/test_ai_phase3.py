"""Build-prompt Phase 3: feature snapshots, the append-only verdict log, supersede/SEBI rules, reviewer cap,
SEBI CSV import, closed-outcome migration, case memory similarity, L1/L3 in the snapshot."""
import math
import uuid
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.alerts.manager import create_or_update_alert, escalate_alert
from app.db.models import AlertFeatures, AlertStatusEvent, Base, Case, Instrument, InstrumentType, Verdict, VerdictImmutable
from app.nirikshak_ai.case_memory import CaseMemory
from app.nirikshak_ai.schema import FEATURE_NAMES, SCHEMA_VERSION, upgrade
from app.services import verdict_service as vs


@pytest.fixture
def db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def _instr(db, sym="TESTCO"):
    i = Instrument(id=str(uuid.uuid4()), symbol=sym, exchange="NSE", instrument_type=InstrumentType.EQUITY,
                   avg_daily_volume_30d=500_000.0, avg_order_size_30d=500.0, avg_daily_turnover_30d=5e7)
    db.add(i); db.commit()
    return i


def _alert(db, inst, day=date(2024, 1, 15), score=0.7, pattern="coordinated_pump"):
    start = datetime(day.year, day.month, day.day, 5, 0)
    a, _ = create_or_update_alert(db, inst, pattern, score, "high", ["A1"], start, start + timedelta(hours=1),
                                  "test", event_date=day)
    return a


def test_snapshot_on_create_and_first_kept_on_update(db):
    inst = _instr(db)
    a = _alert(db, inst, score=0.6)
    snap = db.query(AlertFeatures).filter_by(alert_id=a.id).one()
    assert snap.schema_version == SCHEMA_VERSION and snap.feature_names == list(FEATURE_NAMES)
    f = dict(zip(snap.feature_names, snap.features))
    assert f["pump_score"] == 0.6 and f["liquidity_illiquid"] == 1.0
    assert f["l1_log_volume_pz"] is None          # no market data → missing, not 0
    _alert(db, inst, score=0.9)               # same day, higher score: dedup update
    db.refresh(snap)
    assert dict(zip(snap.feature_names, snap.features))["pump_score"] == 0.6
    assert len(snap.history) == 1 and dict(zip(snap.feature_names, snap.history[0]["features"]))["pump_score"] == 0.9


def test_snapshot_takes_l1_l3_from_the_day_before(db):
    from app.platform.profile import get_platform
    ms = get_platform().market_store
    for d, v in ((date(2024, 1, 12), 2.5), (date(2024, 1, 15), 99.0)):
        ms.write("residuals", d, pd.DataFrame({"symbol": ["TESTCO"], "log_volume_pz": [v], "cusum_volume_up": [1.5]}))
        ms.write("anomaly", d, pd.DataFrame({"symbol": ["TESTCO"], "anomaly_score": [v], "anomaly_z": [3.1],
                                             "score_source": ["joint"], "driver": ["volume"]}))
    a = _alert(db, _instr(db))
    snap = db.query(AlertFeatures).filter_by(alert_id=a.id).one()
    f = dict(zip(snap.feature_names, snap.features))
    assert f["l1_log_volume_pz"] == 2.5 and f["l1_cusum_volume_up"] == 1.5 and f["l3_anomaly_score"] == 2.5
    assert snap.context["l3_day"] == "2024-01-12" and snap.context["l3_winner"] == "joint"


def test_verdict_log_is_immutable(db):
    a = _alert(db, _instr(db))
    v = vs.record_verdict(db, a.id, "false_positive", "analyst", "asha")
    v.notes = "edited"
    with pytest.raises(VerdictImmutable):
        db.commit()
    db.rollback()
    with pytest.raises(VerdictImmutable):
        db.delete(db.get(Verdict, v.id)); db.commit()
    db.rollback()
    with pytest.raises(vs.VerdictError):
        vs.record_verdict(db, a.id, "guilty", "analyst", "asha")


def test_supersede_and_sebi_override(db):
    a = _alert(db, _instr(db))
    v1 = vs.record_verdict(db, a.id, "false_positive", "analyst", "asha")
    v2 = vs.record_verdict(db, a.id, "confirmed_manipulation", "analyst", "asha", supersedes_verdict_id=v1.id)
    assert vs.effective_verdict(db, a.id).id == v2.id
    s = vs.record_verdict(db, a.id, "false_positive", "sebi_order", "SEBI", order_type="interim")
    assert s.weight == 2.0
    vs.record_verdict(db, a.id, "confirmed_manipulation", "analyst", "ravi")   # later analyst can't override SEBI
    assert vs.effective_verdict(db, a.id).id == s.id
    case = db.get(Case, a.id)
    assert case.label == "false_positive" and case.weight == 2.0 and case.pattern_type == "coordinated_pump"


def test_reviewer_cap():
    cases = [{"pattern_type": "p", "reviewer": "a", "weight": 1.0, "label": "false_positive"}] * 8 + \
            [{"pattern_type": "p", "reviewer": "b", "weight": 1.0, "label": "confirmed_manipulation"}] * 2 + \
            [{"pattern_type": "p", "reviewer": "c", "weight": 1.0, "label": "inconclusive"}]
    w = vs.training_weights(cases, cap=0.6)
    share_a = sum(w[:8]) / sum(w)
    assert share_a == pytest.approx(0.6) and w[-1] == 0.0
    solo = vs.training_weights(cases[:3], cap=0.6)          # only one reviewer: nothing to rebalance against
    assert solo == [1.0, 1.0, 1.0]


def test_sebi_csv_import_matches_and_reports_unmatched(db, tmp_path):
    inst = _instr(db)
    a = _alert(db, inst, day=date(2024, 3, 5))
    p = tmp_path / "orders.csv"
    p.write_text("order_ref,order_date,order_url,order_type,symbol,exchange,period_start,period_end,pattern_type,outcome\n"
                 "WTM/1,2025-01-10,http://x,final,TESTCO,NSE,2024-03-01,2024-03-31,coordinated_pump,confirmed\n"
                 "WTM/2,2025-01-10,http://x,final,NOPE,NSE,2024-03-01,2024-03-31,coordinated_pump,confirmed\n",
                 encoding="utf-8")
    prev = vs.import_sebi_orders(db, str(p), dry_run=True)
    assert len(prev["matched"]) == 1 and db.query(Verdict).count() == 0
    res = vs.import_sebi_orders(db, str(p))
    assert [m["alert_id"] for m in res["matched"]] == [a.id]
    assert [u["order_ref"] for u in res["unmatched"]] == ["WTM/2"]
    v = vs.effective_verdict(db, a.id)
    assert v.source == "sebi_order" and v.weight == 3.0 and v.label == "confirmed_manipulation"


def test_closed_outcomes_become_verdicts_once(db):
    inst = _instr(db)
    old = _alert(db, inst, day=date(2024, 1, 10))
    db.add(AlertStatusEvent(alert_id=old.id, kind="transition", from_status="open", to_status="closed",
                            reason="pre-existing", outcome="confirmed_manipulation", actor="asha"))
    db.commit()
    assert vs.migrate_status_outcomes(db) == 1 and vs.migrate_status_outcomes(db) == 0
    v = vs.effective_verdict(db, old.id)
    assert v.source == "analyst" and v.reviewer == "asha" and v.label == "confirmed_manipulation"
    new = _alert(db, inst, day=date(2024, 1, 11))
    escalate_alert(db, new, "closed", notes="reviewed the trades, nothing there", actor="ravi", outcome="false_positive")
    assert vs.effective_verdict(db, new.id).label == "false_positive"
    assert vs.migrate_status_outcomes(db) == 0


def test_case_memory_similarity_toy():
    cm = CaseMemory(3)
    rng = np.random.default_rng(0)
    for i in range(20):
        cm.add([5 + rng.normal(0, .1), 0 + rng.normal(0, .1), np.nan], "confirmed_manipulation", f"c{i}", "p")
        cm.add([0 + rng.normal(0, .1), 5 + rng.normal(0, .1), 1.0], "false_positive", f"f{i}", "p")
    cm.add([5, 0, 0], "false_positive", "other", "q")
    r = cm.similar([5, 0, np.nan], k=5, pattern_type="p")
    assert all(c["label"] == "confirmed_manipulation" for c in r["cases"])
    assert r["reason"] == "5 of 5 nearest past cases were confirmed"
    assert all("other" != c["alert_id"] for c in r["cases"])
    cm2 = CaseMemory(3); cm2.load_state_dict(cm.state_dict())
    assert cm2.similar([0, 5, 1], k=3) == cm.similar([0, 5, 1], k=3)


def test_schema_upgrade_pads_missing_with_nan():
    v = upgrade(["pump_score", "rule_score"], [0.4, 0.4])
    assert len(v) == len(FEATURE_NAMES) and v[FEATURE_NAMES.index("pump_score")] == 0.4
    assert math.isnan(v[FEATURE_NAMES.index("basis_score")])
