"""Architecture Phase G: L5 fusion, case_priority, learned weights (SYNTHETIC verdicts)."""
import json
from types import SimpleNamespace

import numpy as np
import pytest

from app.nirikshak_ai import fusion as fu
from app.nirikshak_ai.benchmark import case_ranking
from app.nirikshak_ai.engine import NirikshakEngine
from app.nirikshak_ai.schema import FEATURE_NAMES_V1
from app.services import verdict_service as vs


def test_fixed_formula_without_heads_orders_like_anomaly_plus_detector():
    rng = np.random.default_rng(0)
    a, det = rng.random(50), rng.random(50) * (rng.random(50) > 0.5)
    p = [fu.priority(fu.components(detector=d, anomaly=x), fu.FIXED)[0] for x, d in zip(a, det)]
    assert np.array_equal(np.argsort(-np.array(p), kind="stable"), np.argsort(-(a + det), kind="stable"))
    v, br = fu.priority(fu.components(detector=0.8, anomaly=0.4, verdict_head=0.9), fu.FIXED)
    assert v == pytest.approx((0.35 * 0.8 + 0.35 * 0.4 + 0.2 * 0.9) / 0.9) and set(br) == {"detector", "anomaly", "verdict_head"}


def test_benchmark_case_ranking_matches_case_list_formula():
    rng = np.random.default_rng(1)
    n = 40
    a, z = rng.random(n), rng.normal(2, 2, n)
    res = SimpleNamespace(l3=SimpleNamespace(anomaly_score=a, anomaly_z=z),
                          l1=SimpleNamespace(symbols=[f"S{i}" for i in range(n)], cusum=rng.random((n, 3)) * 8))
    sigs = lambda dd, l1: [{"symbol": "S3", "score": 0.9}]
    r = case_ranking(res, None, sigs, 3.0)
    member = (z > 3) | (np.arange(n) == 3)
    assert np.all(np.isneginf(r[~member]))
    want = (a + np.where(np.arange(n) == 3, 0.9, 0.0)) / 2
    assert np.allclose(r[member], want[member])
    w = {**fu.FIXED, "detector": 0.3, "cusum_volume_up": 0.05}
    r2 = case_ranking(res, None, sigs, 3.0, w)
    assert not np.allclose(r2[member], r[member])            # learned weights change the case list order


def _records(n, seed):
    """Labels depend on persistence (CUSUM volume) and the verdict head; detector/anomaly are noise."""
    rng = np.random.default_rng(seed)
    out = []
    for _ in range(n):
        cus = rng.random() * 8
        vh = rng.random()
        y = int(cus / 8 * 0.6 + vh * 0.4 + rng.normal(0, 0.08) > 0.62)
        out.append((fu.components(detector=rng.random(), anomaly=rng.random(), verdict_head=vh,
                                  cusum={"cusum_volume_up": cus, "cusum_delivery_down": rng.random() * 8,
                                         "cusum_return_up": rng.random() * 8}), y))
    return out


def test_learned_fusion_beats_fixed_on_held_out_and_stays_on_the_simplex():
    learner = fu.FusionLearner(k=20)
    for comp, y in _records(300, seed=0):
        learner.update(comp, y)
        w = np.array(list(learner.weights.values()))
        assert np.all((w >= 0) & (w <= 1)) and abs(w.sum() - 1) < 1e-6
    test = _records(400, seed=1)
    X, y = fu._matrix([[[c[k] for k in fu.COMPONENTS], t] for c, t in test])
    fixed = fu.precision_at_k(X, y, np.array([fu.FIXED[c] for c in fu.COMPONENTS]), 20)
    learned = fu.precision_at_k(X, y, np.array([learner.weights[c] for c in fu.COMPONENTS]), 20)
    assert learned > fixed, (learned, fixed, learner.weights)
    assert learner.weights["cusum_volume_up"] > 0                      # persistence earned weight from verdicts


def test_no_learning_before_30_verdicts_with_8_per_class():
    learner = fu.FusionLearner()
    for comp, _ in _records(29, seed=2):
        assert learner.update(comp, 1) is None
    assert learner.weights == fu.FIXED


def _rec(i, y, cus):
    x = [None] * len(FEATURE_NAMES_V1)
    ix = {n: k for k, n in enumerate(FEATURE_NAMES_V1)}
    x[ix["rule_score"]] = 0.6 + 0.01 * (i % 7)
    x[ix["l3_anomaly_score"]] = (i * 37 % 100) / 100
    x[ix["l1_cusum_volume_up"]] = cus
    return {"verdict_id": f"v{i}", "alert_id": f"a{i}", "label": "confirmed_manipulation" if y else "false_positive",
            "weight": 1.0, "reviewer": f"r{i % 3}", "pattern_type": "volume_spike", "features": x, "is_demo": True}


def test_engine_emits_fusion_events_and_replays_identically():
    def run():
        eng, evs = NirikshakEngine(vs.config()), []
        rng = np.random.default_rng(3)
        for i in range(120):
            y = int(rng.random() < 0.4)
            evs += [e for e in eng.learn(_rec(i, y, 6.0 * y + rng.random()), version=i + 1)["events"]
                    if e["event_type"] == "fusion_weights_changed"]
        return eng, evs
    e1, ev1 = run()
    e2, ev2 = run()
    assert ev1 and ev1 == ev2
    assert json.dumps(e1.state_dict(), sort_keys=True) == json.dumps(e2.state_dict(), sort_keys=True)
    assert e1.fusion.weights["cusum_volume_up"] > 0
    pr = e1.priority(_rec(999, 1, 7.0)["features"], "volume_spike")
    assert pr["fusion_learned"] and "cusum_volume_up" in pr["breakdown"]
