"""Build-prompt Phase 6: near-misses, adaptive thresholds, versioned knowledge base (SYNTHETIC verdicts)."""
import hashlib
import json
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.alerts.manager import create_or_update_alert
from app.db.models import Base, DetectorCandidate, Instrument, InstrumentType, KbSnapshot, KbVersion
from app.detection import threshold_registry as registry
from app.nirikshak_ai import thresholds as th
from app.services import ai_service, threshold_service as ts
from app.services import verdict_service as vs
from app.workers.detection_worker import capture_near_misses, detect_volume_spike

REGISTRY_FILE = Path(registry.__file__)
SEG = "mid|equity"


@pytest.fixture
def db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()
    ai_service.reset_cache()
    registry.set_adapted({})


def _cfg(monkeypatch, **over):
    base = vs.config()
    for k, v in over.items():
        base[k] = {**base[k], **v} if isinstance(v, dict) else v
    monkeypatch.setattr(vs, "config", lambda: json.loads(json.dumps(base)))


def _inst(db, i, vol=5e6):
    inst = Instrument(id=str(uuid.uuid4()), symbol=f"T{i}", exchange="NSE", instrument_type=InstrumentType.EQUITY,
                      avg_daily_volume_30d=vol, avg_order_size_30d=500.0, avg_daily_turnover_30d=5e7)
    db.add(inst); db.commit()
    return inst


def _alert(db, i, score, pattern="volume_spike", source="synthetic_demo"):
    inst = _inst(db, i)
    d = date(2024, 1, 1) + timedelta(days=i)
    start = datetime(d.year, d.month, d.day, 5, 0)
    a, _ = create_or_update_alert(db, inst, pattern, score, "high" if score > 0.7 else "medium", ["A"], start,
                                  start + timedelta(hours=1), "synthetic", event_date=d, source=source)
    return a


def _verdict(db, a, y, reviewer=None):
    return vs.record_verdict(db, a.id, "confirmed_manipulation" if y else "false_positive", "analyst",
                             reviewer or f"r{hash(a.id) % 3}")


def _near_misses(db, n, ratio=2.5):
    inst = _inst(db, 1000)
    ids = []
    for k in range(n):
        day = date(2024, 6, 1) + timedelta(days=k)
        with registry.segment_context(SEG), capture_near_misses() as buf:
            assert detect_volume_spike("X", ratio * 100, 100, 10.0, 1.0, day) is None
        assert ts.log_near_misses(db, inst, buf, "synthetic_demo") == 1
        assert ts.log_near_misses(db, inst, buf, "synthetic_demo") == 0      # one per instrument / threshold / day
        ids.append(db.query(DetectorCandidate).filter_by(event_date=day).one().id)
    return ids


# -- limits and proposal rules -------------------------------------------------------------------------
def test_step_and_bounds_are_hard_limits():
    e = registry.get_entry("volume_spike_medium_x")
    assert th.bounded_step(3.0, +1, e) == pytest.approx(3.3) and th.bounded_step(3.0, -1, e) == pytest.approx(2.7)
    assert th.bounded_step(4.4, +1, e) == 4.5 and th.bounded_step(2.1, -1, e) == 2.0
    assert not th.within_limits(3.0, 3.5, e) and not th.within_limits(4.5, 4.6, e) and th.within_limits(3.0, 3.3, e)
    v = 3.0
    for _ in range(50):
        v = th.bounded_step(v, +1, e)
    assert v == e["max"]
    fixed = registry.get_entry("min_history_days")
    assert fixed["min"] == fixed["max"] == fixed["value"]       # non-adaptable thresholds can't move


def test_no_proposal_with_fewer_than_20_samples():
    e, c = registry.get_entry("zscore_medium"), vs.config()["thresholds"]
    assert th.propose(4.0, e, 0, 19, 0, 0, c) is None
    assert th.propose(4.0, e, 0, 10, 5, 9, c) is None            # 19 reviewed samples in total
    p = th.propose(4.0, e, 1, 19, 0, 0, c)
    assert p["direction"] == "raise" and p["new"] == pytest.approx(4.4) and p["posterior"]["precision_upper_90"] < 0.5


def test_low_precision_proposes_raise_and_suggest_mode_waits(db):
    for i in range(20):
        _verdict(db, _alert(db, i, 0.55), y=int(i == 0))
    props = ts.pending(db)
    assert len(props) == 1 and props[0].payload["direction"] == "raise" and props[0].payload["segment"] == SEG
    assert ts.current_value(db, "volume_spike_medium_x", SEG) == 3.0 and registry.adapted() == {}
    with registry.segment_context(SEG):
        assert detect_volume_spike("X", 310, 100, 10.0, 1.0, date(2024, 6, 1)) is not None   # 3.1x still fires
    ts.approve(db, props[0].version, actor="asha")
    with registry.segment_context(SEG):
        assert detect_volume_spike("X", 310, 100, 10.0, 1.0, date(2024, 6, 1)) is None       # now needs 3.3x
    with registry.segment_context("liquid|equity"):
        assert detect_volume_spike("X", 310, 100, 10.0, 1.0, date(2024, 6, 1)) is not None   # other segments untouched


def test_near_miss_confirmations_lower_the_threshold(db):
    for i in range(17):
        _verdict(db, _alert(db, i, 0.8), y=1)              # precision is fine: no raise
    ids = _near_misses(db, 3)
    cand = db.get(DetectorCandidate, ids[0])
    assert cand.value == pytest.approx(2.5) and cand.threshold_value == 3.0 and cand.segment == SEG
    for cid in ids:
        ts.review_candidate(db, cid, "confirmed_manipulation", "asha")
    with pytest.raises(vs.VerdictError):
        ts.review_candidate(db, ids[0], "false_positive", "ravi")     # reviews are written once
    p = ts.pending(db)
    assert len(p) == 1 and p[0].payload["direction"] == "lower" and p[0].payload["new"] == pytest.approx(2.7)
    ts.approve(db, p[0].version, actor="asha")
    assert ts.current_value(db, "volume_spike_medium_x", SEG) == pytest.approx(2.7)


def test_cooldown_and_auto_mode(db, monkeypatch):
    _cfg(monkeypatch, thresholds={"mode": "auto"})
    for i in range(20):
        _verdict(db, _alert(db, i, 0.55), y=0)
    applied = [e for e in db.query(KbVersion).all() if e.event_type == "threshold_applied"]
    assert len(applied) == 1 and applied[0].actor == "engine"
    for i in range(20, 45):
        _verdict(db, _alert(db, i, 0.55), y=0)
    assert len([e for e in db.query(KbVersion).all() if e.event_type == "threshold_applied"]) == 1   # 7-day cooldown
    later = ts.evaluate(db, "volume_spike_medium_x", SEG, now=datetime.utcnow() + timedelta(days=8))
    assert later is not None and ts.current_value(db, "volume_spike_medium_x", SEG) == pytest.approx(3.3 * 1.1)


def test_reject_closes_a_proposal(db):
    for i in range(20):
        _verdict(db, _alert(db, i, 0.55), y=0)
    p = ts.pending(db)[0]
    ts.reject(db, p.version, actor="asha", reason="segment too small to judge")
    assert ts.pending(db) == [] and ts.current_value(db, "volume_spike_medium_x", SEG) == 3.0
    with pytest.raises(ValueError):
        ts.approve(db, p.version, actor="asha")


# -- knowledge base ------------------------------------------------------------------------------------
def _pump_stream(db, n, start=0, flip=False):
    out = []
    rng = np.random.default_rng(start)
    for i in range(start, start + n):
        y = int(i % 2 == 0)
        score = float(np.clip((0.85 if y else 0.55) + rng.normal(0, 0.02), 0.51, 0.99))
        a = _alert(db, i, score, pattern="coordinated_pump")
        _verdict(db, a, (1 - y) if flip else y, reviewer=f"r{i % 3}")
        out.append(a)
    return out


def test_rollback_restores_identical_predictions_and_history_is_kept(db):
    alerts = _pump_stream(db, 40)
    v = ai_service.current_version(db)
    probe = alerts[5].id
    before = ai_service.assess(db, probe)["probability"]
    _pump_stream(db, 10, start=40, flip=True)
    assert ai_service.assess(db, probe)["probability"] != before
    n_events = db.query(KbVersion).count()
    ai_service.rollback(db, v, actor="asha", reason="bad batch")
    assert ai_service.assess(db, probe)["probability"] == before
    assert db.query(KbVersion).count() == n_events + 1
    assert ai_service.catch_up(db) == 0            # rolled-back verdicts are not re-learned at next start
    ai_service.reset_cache()
    assert ai_service.assess(db, probe)["probability"] == before


def test_freeze_blocks_learning_and_unfreeze_catches_up(db):
    alerts = _pump_stream(db, 10)
    learned = ai_service.status(db)["learned"]
    ai_service.freeze(db, actor="asha", reason="audit")
    a = _alert(db, 99, 0.9, pattern="coordinated_pump")
    r = vs.record_verdict(db, a.id, "confirmed_manipulation", "analyst", "asha")
    assert ai_service.status(db)["learned"] == learned and vs.effective_verdict(db, a.id).id == r.id
    for i in range(20):                                         # no threshold proposals while frozen either
        _verdict(db, _alert(db, 200 + i, 0.55), y=0)
    assert ts.pending(db) == []
    assert ai_service.unfreeze(db, actor="asha") == 21
    assert ai_service.status(db)["learned"] == learned + 21 and alerts


def test_automatic_safety_rollback_on_bad_labels(db, monkeypatch):
    _cfg(monkeypatch, safety={"window": 20, "worsen_pct": 25})
    _pump_stream(db, 40)
    good_version = ai_service.current_version(db)
    _pump_stream(db, 30, start=40, flip=True)           # labels are inverted: log-loss blows up
    rb = [e for e in db.query(KbVersion).all() if e.event_type == "rollback"]
    assert rb and rb[0].payload["automatic"] and rb[0].actor == "engine" and rb[0].payload["scope"] == "learners"
    assert rb[0].payload["to_version"] <= good_version + 20
    st = ai_service.status(db)
    assert st["frozen"]["thresholds"] and not st["frozen"]["learning"] and st["safety_rollback"]["automatic"]


def test_snapshots_shortcut_rebuild_without_changing_it(db, monkeypatch):
    _cfg(monkeypatch, snapshot_every=10)
    _pump_stream(db, 25)
    assert db.query(KbSnapshot).count() >= 2
    full = json.dumps(ai_service.rebuild(db, use_snapshots=False).state_dict(), sort_keys=True)
    assert json.dumps(ai_service.rebuild(db).state_dict(), sort_keys=True) == full
    first = vs.effective_verdict(db, db.query(KbVersion).filter_by(event_type="verdict_learned").first().payload["alert_id"])
    vs.record_verdict(db, first.alert_id, "inconclusive", "analyst", "asha", supersedes_verdict_id=first.id)
    full = json.dumps(ai_service.rebuild(db, use_snapshots=False).state_dict(), sort_keys=True)
    assert json.dumps(ai_service.rebuild(db).state_dict(), sort_keys=True) == full   # stale snapshots ignored


def test_diff_export_import(db, tmp_path):
    _pump_stream(db, 12)
    v1 = ai_service.current_version(db)
    _pump_stream(db, 4, start=12)
    d = ai_service.diff(db, v1, ai_service.current_version(db))
    assert d["state"]["n_changed"] > 0 and {e["event_type"] for e in d["events_between"]} == {"verdict_learned"}
    out = ai_service.export_kb(db, str(tmp_path / "kb.json"))
    assert out["verdicts"] == 16
    other = sessionmaker(bind=create_engine("sqlite:///:memory:"))()
    Base.metadata.create_all(other.get_bind())
    from app.db.models import Alert, AlertFeatures
    for model in (Instrument, Alert, AlertFeatures):
        for row in db.query(model).all():
            other.merge(row)
    other.commit()
    res = ai_service.import_kb(other, str(tmp_path / "kb.json"))
    assert res["state_matches"] and res["verdicts"] == 16
    with pytest.raises(ValueError):
        ai_service.import_kb(other, str(tmp_path / "kb.json"))


def test_base_registry_file_unchanged_by_adaptation(db):
    h = hashlib.sha256(REGISTRY_FILE.read_bytes()).hexdigest()
    for i in range(20):
        _verdict(db, _alert(db, i, 0.55), y=0)
    ts.approve(db, ts.pending(db)[0].version, actor="asha")
    ai_service.rollback(db, 1, actor="asha")
    assert hashlib.sha256(REGISTRY_FILE.read_bytes()).hexdigest() == h
    assert registry.base("volume_spike_medium_x") == 3.0 and registry.adapted() == {}
