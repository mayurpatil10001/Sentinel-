"""Architecture Phase H: emerging patterns + feature library (all SYNTHETIC)."""
import uuid
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.alerts.manager import create_or_update_alert
from app.db.models import Alert, Base, Instrument, InstrumentType, KbVersion
from app.nirikshak_ai.emerging import DIMS, EmergingPatterns
from app.nirikshak_ai.feature_library import CATALOGUE, FeatureSelector, compute, mutual_information
from app.services import ai_service, emerging_service
from app.services import verdict_service as vs


@pytest.fixture
def db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()
    ai_service.reset_cache()


def _platform():
    from app.platform.profile import get_platform
    return get_platform()


NOVEL = {"log_return_pz": 0.2, "log_volume_pz": -0.3, "delivery_pct_pz": 4.5, "log_turnover_pz": -0.2,
         "range_pz": 3.8, "oi_change_pz": np.nan, "basis_pz": np.nan}


def _trading_days(start, n):
    d, out = start, []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def test_novel_pattern_surfaces_as_candidate_after_three_weeks_and_promotion_alerts(db, monkeypatch):
    p = _platform()
    ms = p.market_store
    rng = np.random.default_rng(0)
    days = _trading_days(date(2025, 3, 3), 25)            # Monday 3 March → 5 weeks
    first_candidate = None
    for k, day in enumerate(days):
        syms = [f"N{k}"] if k % 2 == 0 else []                 # the novel profile, ~2-3 times a week
        noise = [f"R{k}_{j}" for j in range(3)]                # unexplained anomalies with random profiles
        rows = []
        for s in syms:
            rows.append({"symbol": s, **{d: (v + rng.normal(0, 0.3) if v == v else np.nan) for d, v in NOVEL.items()}})
        for s in noise:
            rows.append({"symbol": s, **{d: rng.normal(0, 4) for d in DIMS}})
        ms.write("residuals", day, pd.DataFrame(rows))
        res = emerging_service.process_day(p, day, syms + noise)
        if res["candidates"] and first_candidate is None:
            first_candidate = (k, res["candidates"])
    assert first_candidate is not None
    k, evs = first_candidate
    assert days[k].isocalendar()[1] == days[0].isocalendar()[1] + 3        # surfaces when week 3 is complete
    assert len(evs) == 1 and len(evs[0]["weeks"]) >= 3 and evs[0]["members"] >= 5
    rows = emerging_service.rows(p)
    cand = next(r for r in rows if r["status"] == "candidate")
    assert cand["profile"]["delivery_pct_pz"] == pytest.approx(4.5, abs=0.5)
    assert all(r["status"] != "candidate" or r["id"] == cand["id"] for r in rows)     # noise does not persist

    out = emerging_service.promote(p, db, cand["id"], "Delivery squeeze", actor="asha")
    assert out["pattern_type"] == "emerging_delivery_squeeze"
    assert db.query(KbVersion).filter_by(event_type="pattern_promoted").count() == 1
    day = date(2025, 4, 14)
    ms.write("residuals", day, pd.DataFrame([{"symbol": "NEWCO", **{d: (v if v == v else np.nan) for d, v in NOVEL.items()}}]))
    res = emerging_service.process_day(p, day, ["NEWCO"])
    assert [m["symbol"] for m in res["matches"]] == ["NEWCO"]
    assert emerging_service.alert_matches(db, res["matches"]) == 1
    a = db.query(Alert).one()
    assert a.pattern_type == "emerging_delivery_squeeze" and a.source == "eod_history" and a.score >= 0.45
    assert "NOT a finding of manipulation" in a.explanation


def test_dismiss_and_promote_rules():
    em = EmergingPatterns({"min_weeks": 1, "min_members": 1})
    em.add_week("2025-W10", [("2025-03-03", "A", [5, 5, 5, 0, 0, None, None])])
    c = em.clusters[0]
    assert c["status"] == "candidate"
    em.promote(c["id"], "x")
    with pytest.raises(ValueError):
        em.promote(c["id"], "again")                   # only candidates can be promoted
    em2 = EmergingPatterns({"min_weeks": 3})
    em2.add_week("2025-W10", [("d", "A", [5, 5, 5, 0, 0, None, None])])
    with pytest.raises(ValueError):
        em2.promote(em2.clusters[0]["id"], "too early")
    em2.dismiss(em2.clusters[0]["id"])
    em2.add_week("2025-W11", [("d", "B", [5, 5, 5, 0, 0, None, None])])
    assert len(em2.clusters) == 1 and em2.clusters[0]["status"] == "dismissed"   # absorbed, not new


def test_catalogue_features_computed_from_history():
    hist = [{"log_volume_pz": v, "delivery_pct_pz": 1.0, "log_return_pz": 2.0} for v in (1, 2, 3, 4, 5, 6)]
    f = compute(hist)
    assert f["lib_log_volume_pz_mean5"] == pytest.approx(4.0) and f["lib_log_volume_pz_lag1"] == 5
    assert f["lib_volume_minus_delivery_pz"] == 5.0 and f["lib_return_x_volume_pz"] == 12.0
    assert np.isnan(f["lib_basis_pz_mean5"])                     # missing stays missing
    assert mutual_information([0, 0, 1, 1] * 10, [0, 0, 1, 1] * 10) == pytest.approx(1.0)


def test_selector_only_uses_catalogue_and_two_changes_a_week():
    names = ("not_in_catalogue",) + CATALOGUE
    rng = np.random.default_rng(0)
    y = rng.integers(0, 2, 60)
    X = np.full((60, len(names)), np.nan)
    X[:, 0] = y * 10                                          # perfectly informative but NOT in the catalogue
    for j in (1, 2, 3):
        X[:, j] = y * 3 + rng.normal(0, 0.1, 60)
    sel = FeatureSelector({"min_cases": 30})
    ev = sel.step("2025-W10", names, X.tolist(), y.tolist())
    assert len(ev) == 2 and set(sel.active) <= set(CATALOGUE) and "not_in_catalogue" not in sel.active
    assert sel.step("2025-W10", names, X.tolist(), y.tolist()) == []
    assert len(sel.step("2025-W11", names, X.tolist(), y.tolist())) == 1     # the third one, next week


def test_engine_activates_feature_and_rollback_restores_the_previous_set(db):
    ms = _platform().market_store
    n = 40
    truth = {f"F{i}": int(i % 2 == 0) for i in range(n)}
    rng = np.random.default_rng(1)
    for k, day in enumerate(_trading_days(date(2025, 1, 6), 6)):
        ms.write("residuals", day, pd.DataFrame([{"symbol": s, "log_volume_pz": 3.0 * y + rng.normal(0, 0.2),
                                                  "delivery_pct_pz": rng.normal()} for s, y in truth.items()]))
    for i, (s, y) in enumerate(truth.items()):
        inst = Instrument(id=str(uuid.uuid4()), symbol=s, exchange="NSE", instrument_type=InstrumentType.EQUITY,
                          avg_daily_volume_30d=5e6)
        db.add(inst); db.commit()
        d = date(2025, 2, 3) + timedelta(days=i)
        st = datetime(d.year, d.month, d.day, 5)
        a, _ = create_or_update_alert(db, inst, "coordinated_pump", 0.7, "high", [], st, st + timedelta(hours=1),
                                      "synthetic", event_date=d, source="synthetic_demo")
        vs.record_verdict(db, a.id, "confirmed_manipulation" if y else "false_positive", "analyst", f"r{i % 3}")
        if i == 20:
            before = ai_service.current_version(db)
    act = db.query(KbVersion).filter_by(event_type="feature_activated").all()
    assert act and all(e.payload["feature"] in CATALOGUE for e in act)
    assert len(act) <= 2                                       # all verdicts were written this week
    active = ai_service.status(db)["feature_library"]["active"]
    assert active and all(f.startswith("lib_log_volume_pz") for f in active)   # the informative family
    ai_service.rollback(db, before, actor="asha")
    assert ai_service.status(db)["feature_library"]["active"] == []
