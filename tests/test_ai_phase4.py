"""Build-prompt Phase 4: online learners from scratch."""
import json

import numpy as np
import pytest

from app.nirikshak_ai.learners import HedgeEnsemble, OnlineGaussianNB, OnlineLogistic, OnlinePlatt
from app.nirikshak_ai.learners.base import log_loss
from app.nirikshak_ai.metrics import Prequential
from app.nirikshak_ai.models import PatternModels


def _stream(n=500, d=5, seed=0, sep=3.0):
    rng = np.random.default_rng(seed)
    y = rng.integers(0, 2, n)
    X = rng.normal(0, 1, (n, d)) + (2 * y[:, None] - 1) * sep / 2 * np.array([1, 1, 0, 0, 0])
    return X, y


def _final_loss(m, X, y, Xt, yt):
    for x, t in zip(X, y):
        m.update(x, int(t))
    return np.mean([log_loss(m.predict_proba(x), int(t)) for x, t in zip(Xt, yt)])


@pytest.mark.parametrize("make", [lambda: OnlineLogistic(5), lambda: OnlineGaussianNB(5),
                                  lambda: HedgeEnsemble({"lr": OnlineLogistic(5), "nb": OnlineGaussianNB(5)})])
def test_learners_reach_low_log_loss_on_separable_data(make):
    X, y = _stream()
    Xt, yt = _stream(seed=1)
    assert _final_loss(make(), X, y, Xt, yt) < 0.3


def test_logistic_matches_sklearn_sgd():
    from sklearn.linear_model import SGDClassifier
    X, y = _stream(n=300, sep=1.5)
    ours = OnlineLogistic(5, eta=0.05, l2=1e-3, optimizer="sgd", balance=False)
    sk = SGDClassifier(loss="log_loss", penalty="l2", alpha=1e-3, learning_rate="constant", eta0=0.05,
                       random_state=0)
    for x, t in zip(X, y):
        ours.update(x, int(t))
        sk.partial_fit(x[None, :], [int(t)], classes=[0, 1])
    assert np.allclose(ours.w, sk.coef_[0], atol=1e-6) and abs(ours.b - sk.intercept_[0]) < 1e-6
    Xt, _ = _stream(n=50, seed=3)
    assert np.allclose([ours.predict_proba(x) for x in Xt], sk.predict_proba(Xt)[:, 1], atol=1e-6)


def test_nan_features_are_masked():
    m = OnlineLogistic(3)
    for _ in range(50):
        m.update(np.array([1.0, np.nan, 0.5]), 1)
        m.update(np.array([-1.0, np.nan, -0.5]), 0)
    assert m.w[1] == 0.0 and m.G[1] == 0.0
    nb = OnlineGaussianNB(3)
    nb.update(np.array([1.0, np.nan, 0.0]), 1)
    assert nb.W[1, 1] == 0.0 and np.isfinite(nb.predict_proba(np.array([np.nan, np.nan, np.nan])))


def test_class_weight_capped():
    m = OnlineLogistic(2)
    for _ in range(500):
        m.update(np.zeros(2), 0)
    assert m.class_weight(1) == 10.0 and m.class_weight(0) < 1.01


def test_hedge_shifts_weight_to_better_learner():
    X, y = _stream(n=300)
    e = HedgeEnsemble({"lr": OnlineLogistic(5), "nb": OnlineGaussianNB(5)})
    for x, t in zip(X, y):
        e.update(x, int(t))
    assert abs(sum(e.weights.values()) - 1) < 1e-12 and max(e.weights.values()) > 0.5


def test_platt_corrects_overconfidence():
    rng = np.random.default_rng(0)
    pl = OnlinePlatt(eta=0.05)
    for _ in range(3000):
        y = int(rng.random() < 0.7)
        pl.update(0.99 if y or rng.random() < 0.5 else 0.01, y)   # raw p is badly overconfident
    assert pl.transform(0.99) < 0.97


def test_prequential_metrics():
    m = Prequential(window=3)
    for p, y in [(0.9, 1), (0.8, 0), (0.2, 0), (0.6, 1)]:
        m.record(p, y)
    a, r = m.all_time(), m.rolling()
    assert a["n"] == 4 and r["n"] == 3
    assert a["precision_at_0_5"] == pytest.approx(2 / 3)
    assert a["brier"] == pytest.approx((0.01 + 0.64 + 0.04 + 0.16) / 4)
    assert 0 <= a["ece"] <= 1


def _feed(models, n, pattern, seed=0):
    X, y = _stream(n=n, seed=seed)
    for x, t in zip(X, y):
        models.update(x, int(t), 1.0, pattern)


def test_state_roundtrip_through_json_and_replay_is_bit_identical():
    a, b = PatternModels(5), PatternModels(5)
    _feed(a, 120, "pump"); _feed(b, 120, "pump")
    assert json.dumps(a.state_dict()) == json.dumps(b.state_dict())
    c = PatternModels(5)
    c.load_state_dict(json.loads(json.dumps(a.state_dict())))
    Xt, _ = _stream(n=20, seed=9)
    assert [a.predict(x, "pump")["probability"] for x in Xt] == [c.predict(x, "pump")["probability"] for x in Xt]


def test_cold_start_gating_and_blend():
    m = PatternModels(5, min_verdicts=30, min_per_class=8)
    X, _ = _stream(n=40)
    for i in range(29):
        m.update(X[i], i % 2, 1.0, "pump")
    r = m.predict(X[0], "pump")
    assert r["status"] == "insufficient_evidence" and r["probability"] is None and r["trained_on_n"] == 29
    for i in range(25):                       # 30+ verdicts but one class only: still inactive
        m.update(X[i], 0, 1.0, "basis")
    for i in range(10):
        m.update(X[i], 0, 1.0, "basis")
    assert m.predict(X[0], "basis")["status"] == "insufficient_evidence"
    m.update(X[30], 1, 1.0, "pump")
    r = m.predict(X[0], "pump")
    assert r["status"] == "active" and 0 < r["probability"] < 1 and r["blend_pattern_weight"] == pytest.approx(0.5)
