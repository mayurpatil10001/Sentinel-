"""Build-prompt Phase 5: engine, explanations, drift, AI columns, weak-label head (all SYNTHETIC verdicts)."""
import json
import uuid
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.alerts.manager import create_or_update_alert
from app.db.models import Alert, Base, Instrument, InstrumentType, KbVersion
from app.nirikshak_ai.engine import NirikshakEngine
from app.nirikshak_ai.schema import FEATURE_NAMES_V1
from app.services import ai_service
from app.services import verdict_service as vs


@pytest.fixture
def db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()
    ai_service.reset_cache()


def _alerts(db, n=60, seed=0, source="synthetic_demo"):
    """n alerts on n instruments; the 'true' label is (score > 0.7) with some noise."""
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        inst = Instrument(id=str(uuid.uuid4()), symbol=f"S{seed}_{i}", exchange="NSE",
                          instrument_type=InstrumentType.EQUITY, avg_daily_volume_30d=float(rng.choice([5e4, 5e5, 5e6])),
                          avg_order_size_30d=500.0, avg_daily_turnover_30d=5e7)
        db.add(inst); db.commit()
        y = int(i % 2 == 0)
        score = float(np.clip((0.82 if y else 0.6) + rng.normal(0, 0.04), 0.51, 0.99))
        d = date(2024, 1, 1) + timedelta(days=i)
        start = datetime(d.year, d.month, d.day, 5, 0)
        a, _ = create_or_update_alert(db, inst, "coordinated_pump", score, "high" if score > 0.7 else "medium", ["A"],
                                      start, start + timedelta(hours=1), "synthetic", event_date=d, source=source)
        out.append((a, y))
    return out


def _review(db, alerts, reviewers=("asha", "ravi")):
    for i, (a, y) in enumerate(alerts):
        vs.record_verdict(db, a.id, "confirmed_manipulation" if y else "false_positive", "analyst",
                          reviewers[i % len(reviewers)])


def test_end_to_end_activation_explanation_similar_cases_and_rebuild(db):
    alerts = _alerts(db)
    a0 = db.get(Alert, alerts[0][0].id)
    assert a0.ai_status == "insufficient_evidence" and a0.ai_probability is None   # scored at creation
    assert "AI not yet trained for this pattern (0/30 verdicts" in a0.ai_explanation
    _review(db, alerts[:40])
    st = ai_service.status(db)
    assert st["patterns"]["coordinated_pump"]["active"] and st["learned"] == 40
    res = ai_service.assess(db, alerts[50][0].id)
    assert res["status"] == "active" and 0 < res["probability"] < 1 and res["trained_on_n"] == 40
    assert res["top_features"] and all(f["name"] in FEATURE_NAMES_V1 for f in res["top_features"])
    assert len(res["similar_cases"]["cases"]) == 5 and "nearest past cases were confirmed" in res["similar_cases"]["reason"]
    assert "Estimated probability an analyst/SEBI would confirm" in res["explanation"]
    assert "Trained on synthetic/demo verdicts." in res["explanation"] and "Not a legal determination." in res["explanation"]
    open_alert = db.get(Alert, alerts[50][0].id)
    assert open_alert.ai_status == "active" and open_alert.ai_kb_version == st["kb_version"]   # rescored on KB change
    # high-score alerts look more like confirmed ones
    probs = [ai_service.assess(db, a.id)["probability"] for a, _ in alerts[40:]]
    ys = [y for _, y in alerts[40:]]
    assert np.mean([p for p, y in zip(probs, ys) if y]) > np.mean([p for p, y in zip(probs, ys) if not y])
    live = json.dumps(ai_service.get_engine(db).state_dict(), sort_keys=True)
    assert json.dumps(ai_service.rebuild(db).state_dict(), sort_keys=True) == live
    assert json.dumps(ai_service.rebuild(db).state_dict(), sort_keys=True) == live


def test_correction_rebuilds_to_the_same_state_as_replay(db):
    alerts = _alerts(db, n=12, seed=1)
    _review(db, alerts)
    first = vs.effective_verdict(db, alerts[3][0].id)
    vs.record_verdict(db, alerts[3][0].id, "confirmed_manipulation", "analyst", "asha", supersedes_verdict_id=first.id)
    ev = db.query(KbVersion).order_by(KbVersion.version.desc()).first()
    assert ev.event_type == "verdict_learned" and ev.payload["rebuilt"]
    ai_service.reset_cache()
    assert json.dumps(ai_service.get_engine(db).state_dict()) == json.dumps(ai_service.rebuild(db).state_dict())
    assert ai_service.status(db)["learned"] == 12          # the corrected alert counts once


def test_rebuild_up_to_version_reproduces_earlier_predictions(db):
    alerts = _alerts(db, n=50, seed=2)
    _review(db, alerts[:40])
    v40 = ai_service.current_version(db)
    p40 = ai_service.assess(db, alerts[45][0].id)["probability"]
    _review(db, alerts[40:46])
    past = ai_service.rebuild(db, up_to_version=v40)
    a = db.get(Alert, alerts[45][0].id)
    assert past.score(ai_service._features(db, a), a.pattern_type, alert_id=a.id)["probability"] == p40


def _rec(i, x, y):
    return {"verdict_id": f"v{i}", "alert_id": f"a{i}", "label": "confirmed_manipulation" if y else "false_positive",
            "weight": 1.0, "reviewer": f"r{i % 3}", "pattern_type": "p", "features": list(x), "is_demo": True}


def test_drift_detected_after_label_shift():
    eng = NirikshakEngine(vs.config())
    rng = np.random.default_rng(0)
    d = len(FEATURE_NAMES_V1)
    for i in range(200):
        y = int(rng.random() < 0.5)
        x = np.full(d, np.nan); x[0] = (1.0 if y else -1.0) + rng.normal(0, 0.3)
        assert not eng.learn(_rec(i, x, y))["events"]
    hit = None
    for j in range(200, 400):                    # the relationship flips: what looked confirmed is now dismissed
        y = int(rng.random() < 0.5)
        x = np.full(d, np.nan); x[0] = (-1.0 if y else 1.0) + rng.normal(0, 0.3)
        if eng.learn(_rec(j, x, y))["events"]:
            hit = j
            break
    assert hit is not None and hit - 200 < 60
    assert eng.models.bundles["p"].logistic.lr_scale == 2.0 and eng.status()["patterns"]["p"]["drift"]["events"] == 1


def test_weak_label_head_is_separate_and_never_activates(db):
    from app.platform.profile import get_platform
    alerts = _alerts(db, n=40, seed=3)
    ms = get_platform().market_store
    syms = [db.get(Instrument, a.instrument_id).symbol for a, y in alerts if y]
    for k in range(80):
        day = date(2024, 1, 2) + timedelta(days=k)
        ms.write("asm", day, pd.DataFrame({"symbol": syms + ["OTHER"]}))
        ms.write("gsm", day, pd.DataFrame({"symbol": ["OTHER"]}))
    n = ai_service.learn_weak_labels(db, as_of=date(2024, 6, 1))
    assert n == 40
    st = ai_service.status(db)
    assert st["weak_labels"] == 40 and st["learned"] == 0 and "coordinated_pump" not in st["patterns"]
    res = ai_service.assess(db, alerts[0][0].id)
    assert res["status"] == "insufficient_evidence" and res["weak_probability"] is not None
    assert ai_service.learn_weak_labels(db, as_of=date(2024, 6, 1)) == 0       # once per alert
    assert json.dumps(ai_service.rebuild(db).state_dict()) == json.dumps(ai_service.get_engine(db).state_dict())


def test_weak_label_unknown_without_list_snapshots(db):
    _alerts(db, n=3, seed=4)
    assert ai_service.learn_weak_labels(db, as_of=date(2024, 6, 1)) == 0


def test_live_verdicts_not_flagged_demo(db):
    alerts = _alerts(db, n=4, seed=5, source="eod_history")
    _review(db, alerts)
    assert "synthetic/demo" not in ai_service.assess(db, alerts[0][0].id)["explanation"]
    assert ai_service.status(db)["learned_demo"] == 0
