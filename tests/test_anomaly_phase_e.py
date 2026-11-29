"""
tests/test_anomaly_phase_e.py
=============================
Architecture Phase E: L3 unsupervised anomaly models on synthetic streams
(labelled synthetic: generated here). scikit-learn is used ONLY here, as a
reference for the from-scratch Half-Space Trees.
"""
import json
import os
from datetime import date

import numpy as np
import pytest

from app.nirikshak_ai.anomaly import AnomalyEngine, HalfSpaceTrees, PeerMahalanobis
from app.nirikshak_ai.anomaly.mahalanobis import chi2_to_z

F = 7


def auc(scores, labels) -> float:
    """Probability a random outlier outscores a random inlier (ties count half)."""
    s, y = np.asarray(scores), np.asarray(labels, bool)
    pos, neg = s[y], s[~y]
    return float(((pos[:, None] > neg[None, :]).sum() + 0.5 * (pos[:, None] == neg[None, :]).sum())
                 / (len(pos) * len(neg)))


def stream(n=4000, rate=0.03, seed=0):
    rng = np.random.default_rng(seed)
    X = rng.normal(0, 1, (n, F))
    y = rng.random(n) < rate
    for i in np.where(y)[0]:
        dims = rng.choice(F, 2, replace=False)
        X[i, dims] += rng.choice([-1, 1], 2) * rng.uniform(4, 6, 2)
    return X, y


def test_hst_detects_injected_outliers_streaming():
    X, y = stream()
    hst = HalfSpaceTrees(F, seed=1)
    scores, labels = [], []
    for start in range(0, len(X), 100):          # score each chunk BEFORE learning it
        chunk = X[start:start + 100]
        if hst.windows:
            scores.append(hst.anomaly(chunk))
            labels.append(y[start:start + 100])
        hst.update(chunk)
    a = auc(np.concatenate(scores), np.concatenate(labels))
    assert a > 0.85, f"AUC {a:.3f}"


def test_hst_updates_without_retraining_and_adapts_to_drift():
    rng = np.random.default_rng(3)
    hst = HalfSpaceTrees(F, seed=2)
    structure = (hst.dim.copy(), hst.split.copy())
    hst.update(rng.normal(0, 1, (500, F)))
    shifted = rng.normal(2.5, 1, (200, F))
    before = np.nanmean(hst.anomaly(shifted))
    hst.update(rng.normal(2.5, 1, (1000, F)))     # the market's "normal" moves
    after = np.nanmean(hst.anomaly(shifted))
    assert np.array_equal(hst.dim, structure[0]) and np.array_equal(hst.split, structure[1])
    assert after < before - 0.1


def test_hst_ranking_agrees_with_sklearn_isolation_forest():
    from sklearn.ensemble import IsolationForest

    X, y = stream(n=1500, rate=0.03, seed=5)
    hst = HalfSpaceTrees(F, seed=3)
    hst.update(X)
    ours = hst.anomaly(X)
    ref = -IsolationForest(n_estimators=200, random_state=0).fit(X).score_samples(X)
    rank = lambda v: np.argsort(np.argsort(v))
    spearman = np.corrcoef(rank(ours), rank(ref))[0, 1]
    # "Agrees reasonably": similar ranking, and both separate the injected outliers.
    assert spearman > 0.6, spearman
    assert auc(ours, y) > 0.85 and auc(ref, y) > 0.85, (auc(ours, y), auc(ref, y))


def test_hst_state_json_roundtrip():
    X, _ = stream(n=800)
    a = HalfSpaceTrees(F, seed=4)
    a.update(X[:600])
    b = HalfSpaceTrees(F, seed=999)
    b.load_state_dict(json.loads(json.dumps(a.state_dict())))
    np.testing.assert_array_equal(a.anomaly(X[600:]), b.anomaly(X[600:]))


def test_mahalanobis_catches_broken_correlation_and_attributes_it():
    rng = np.random.default_rng(1)
    cov = np.eye(F)
    cov[0, 1] = cov[1, 0] = 0.9
    m = PeerMahalanobis(F, min_obs=10)
    for _ in range(60):
        m.update(rng.multivariate_normal(np.zeros(F), cov, 50), np.zeros(50, dtype=int))
    x = np.zeros((2, F))
    x[0, :2] = [2.0, -2.0]                         # each moderate, together impossible
    x[1, :2] = [2.0, 2.0]                          # moves together: consistent with the group
    z, attr = m.score(x, np.zeros(2, dtype=int))
    assert z[0] > 3 and z[1] < 1          # D² ≈ 28.6 vs ≈ 4.6 with 20 % shrinkage
    assert np.argsort(-attr[0])[:2].tolist() in ([0, 1], [1, 0])
    d2 = attr.sum(axis=1)
    np.testing.assert_allclose(chi2_to_z(d2, F), z)
    z_cold, _ = PeerMahalanobis(F).score(x, np.zeros(2, dtype=int))
    assert np.isnan(z_cold).all()                  # warming up → no score, not zero


def test_engine_scores_before_learning_and_is_deterministic():
    from tests.test_normality_phase_c import Market, trading_days
    from app.nirikshak_ai.normality import NormalityEngine

    def run():
        mkt, l1, l3 = Market(seed=6), NormalityEngine(), AnomalyEngine()
        out = []
        for d in trading_days(date(2025, 1, 6), 60):
            r = l1.step(mkt.day(d))
            out.append(l3.step(d, r.symbols, r.peer_z, r.peer_group))
        return l3, out

    e1, o1 = run()
    e2, o2 = run()
    assert json.dumps(e1.state_dict(), sort_keys=True) == json.dumps(e2.state_dict(), sort_keys=True)
    last = o1[-1]
    assert np.isfinite(last.anomaly_score).all()
    np.testing.assert_allclose(last.attribution.sum(axis=1), 1.0)
    e3 = AnomalyEngine()
    e3.load_state_dict(json.loads(json.dumps(e1.state_dict())))
    assert e3.last_day == e1.last_day
    with pytest.raises(ValueError, match="in order"):
        e1.step(date(2025, 1, 6), last.symbols, np.zeros((60, F)), np.zeros(60, dtype=int))


def test_engine_flags_an_injected_outlier_day():
    from tests.test_normality_phase_c import Market, trading_days
    from app.nirikshak_ai.normality import FEATURES, NormalityEngine

    mkt, l1, l3 = Market(seed=7), NormalityEngine(), AnomalyEngine()
    days = trading_days(date(2025, 1, 6), 80)
    for d in days[:79]:
        r = l1.step(mkt.day(d))
        l3.step(d, r.symbols, r.peer_z, r.peer_group)
    p = 17
    vol = np.zeros(60)
    vol[p] = np.log(6.0)                           # 6× volume on one instrument
    r = l1.step(mkt.day(days[79], vol_logadd=vol))
    res = l3.step(days[79], r.symbols, r.peer_z, r.peer_group)
    assert int(np.argmax(res.anomaly_z)) == p                       # most anomalous by coverage-weighted z
    assert p in np.argsort(-res.anomaly_score)[:3]                  # and near the top of the daily percentile rank
    assert FEATURES[int(np.argmax(res.attribution[p]))] in ("log_volume", "log_turnover")


def test_service_writes_scores_with_attribution(tmp_path):
    from app.platform.profile import build_platform
    from app.services import anomaly_service, normality_service
    from tests.test_normality_service import DAYS, platform as _unused  # noqa: F401  (fixture shape reused)

    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    from tests.test_normality_phase_c import Market
    import pandas as pd
    from app.ingest.state import IngestState
    mkt, st = Market(seed=4), IngestState(p.data_dir)
    for d in DAYS:
        dd = mkt.day(d)
        p.market_store.write("cm_bhavcopy", d, pd.DataFrame({"symbol": dd.symbols, "series": "EQ", "isin": "X",
                             "open": dd.close, "high": dd.high, "low": dd.low, "close": dd.close,
                             "volume": dd.volume.astype("int64"), "turnover": dd.turnover}))
        p.market_store.write("delivery", d, pd.DataFrame({"symbol": dd.symbols, "series": "EQ",
                                                          "delivery_pct": dd.delivery_pct}))
        for src in ("cm_bhavcopy", "delivery"):
            st.record_gate(d, src, True, 60, [])
    normality_service.run_normality(p, DAYS[0], DAYS[-1])
    out = anomaly_service.run_anomaly(p, DAYS[0], DAYS[-1])
    assert out["days_scored"] == len(DAYS) and out["state_version"] == 1
    df = p.market_store.read(anomaly_service.DATASET, DAYS[-1], DAYS[-1])
    assert {"anomaly_score", "top_features", "attr_log_volume"} <= set(df.columns) and len(df) == 60
    assert anomaly_service.run_anomaly(p, DAYS[0], DAYS[-1])["days_scored"] == 0
    p.job_runner.shutdown()


# ── optional deep autoencoder ─────────────────────────────────────────────────

def test_deep_is_off_and_fails_cleanly_without_torch(monkeypatch):
    from app.nirikshak_ai.anomaly.deep import autoencoder as ae

    monkeypatch.setenv("ENABLE_DEEP", "false")
    assert ae.enabled() is False
    if not ae.torch_available():
        with pytest.raises(RuntimeError, match="needs PyTorch"):
            ae.SequenceAutoencoder(F)


@pytest.mark.deep
def test_deep_autoencoder_reconstruction_error_flags_outliers():
    pytest.importorskip("torch")
    from app.nirikshak_ai.anomaly.deep.autoencoder import SequenceAutoencoder

    rng = np.random.default_rng(0)
    normal = rng.normal(0, 1, (300, 20, F)) * 0.3
    model = SequenceAutoencoder(F)
    for _ in range(20):
        model.update(normal, epochs=5)
    odd = normal[:20].copy()
    odd[:, -3:, 1] += 5
    err_n, _ = model.score(normal[:200])
    err_o, per_feat = model.score(odd)
    assert np.median(err_o) > np.percentile(err_n, 95) and int(np.argmax(per_feat.mean(axis=0))) == 1
