"""
Missing is not zero; per-feature warm-up; cross-sectional scale floor; z cap (synthetic market).
"""
import logging
from datetime import date

import numpy as np

from app.nirikshak_ai.anomaly.inputs import MIN_FEATURE_OBS, Z_CAP, prepare
from app.nirikshak_ai.daily_loop import Brain
from app.nirikshak_ai.normality import FEATURES
from tests.test_normality_phase_c import Market, trading_days

OI, BASIS = FEATURES.index("oi_change"), FEATURES.index("basis")
DAYS = trading_days(date(2025, 1, 6), 80)
FO = 20                                       # the first 20 instruments get F&O data


def with_fo(mkt, d, rng, start, oi=None):
    dd = mkt.day(d)
    if d >= start:
        dd.oi_change[:FO] = rng.normal(0, 0.03, FO) if oi is None else oi
        dd.basis[:FO] = 0.004 + rng.normal(0, 0.0005, FO)
    return dd


def test_fo_features_before_the_data_exists_produce_no_z_and_no_score():
    rng, mkt, brain = np.random.default_rng(0), Market(seed=3), Brain()
    start = DAYS[40]
    for d in DAYS[:40]:                                    # no F&O data at all
        s = brain.step(with_fo(mkt, d, rng, start))
        assert np.isnan(s.l1.z[:, [OI, BASIS]]).all() and np.isnan(s.l1.peer_z[:, [OI, BASIS]]).all()
        assert (s.l3.attribution[:, [OI, BASIS]] == 0).all()
    for k, d in enumerate(DAYS[40:75]):                    # F&O starts for 20 instruments
        s = brain.step(with_fo(mkt, d, rng, start))
        assert np.isnan(s.l1.z[FO:, [OI, BASIS]]).all()     # instruments without F&O: never a z
        if k < MIN_FEATURE_OBS:                            # warm-up: the new features can't move L3 yet
            assert (s.l3.attribution[:, [OI, BASIS]] == 0).all(), k
    assert (s.l3.attribution[:FO, [OI, BASIS]] > 0).any()   # after the warm-up they count
    st = brain.l3.maha.groups
    assert all(np.isfinite(g["cov"]).all() for g in st.values())


def test_a_feature_starting_after_constant_zeros_is_capped(caplog):
    rng, mkt, brain = np.random.default_rng(1), Market(seed=4), Brain()
    for d in DAYS[:50]:                                    # OI change reported as exactly 0 for 50 days
        brain.step(with_fo(mkt, d, rng, DAYS[0], oi=np.zeros(FO)))
    caplog.set_level(logging.INFO, logger="app.nirikshak_ai.anomaly.inputs")
    oi = np.zeros(FO)
    oi[:5] = 0.4                                           # then it suddenly moves
    s = brain.step(with_fo(mkt, DAYS[50], rng, DAYS[0], oi=oi))
    raw = s.l1.peer_z[:5, OI]
    assert (np.abs(raw) > Z_CAP).all()                     # the raw z is huge (history was a constant)
    assert s.caps and {c["feature"] for c in s.caps} >= {"oi_change"}
    assert sum("z cap: " in r.message and "oi_change" in r.message for r in caplog.records) >= 5
    x, _ = prepare(s.l1.symbols, s.l1.peer_z, s.l1.n_obs)
    assert np.nanmax(np.abs(x)) <= Z_CAP                   # nothing above the cap reaches L3 / fusion
    assert np.isfinite(s.l3.anomaly_score[:5]).all() and np.nanmax(s.l3.anomaly_score) < 50


def test_cross_sectional_scale_floor():
    from app.nirikshak_ai.normality.baselines import CROSS_SECTION_FLOOR, RobustBaselines

    b = RobustBaselines(min_obs=1)
    idx = b.ensure([f"S{i}" for i in range(10)])
    X = np.zeros((10, len(FEATURES)))
    rng = np.random.default_rng(0)
    for _ in range(30):
        X[:, 1] = rng.normal(0, 100, 10) * np.r_[np.full(9, 1.0), 1e-6]   # instrument 9: near-constant history
        b.update(idx, X.copy(), np.ones_like(X))
    own = b.scale(idx)                                   # each instrument's own (pre-floor) scale
    _, _, s = b.score(idx, X)
    assert own[9, 1] < 1.0                               # its own history gives only the fixed tiny floor
    assert s[9, 1] == CROSS_SECTION_FLOOR * np.median(own[:, 1])   # floored from the cross-section
    assert np.allclose(s[:9, 1], own[:9, 1])             # normal instruments untouched


def test_prepare_masks_warm_up_and_keeps_nan():
    z = np.array([[1.0, np.nan, 50.0], [2.0, 3.0, -40.0]])
    z = np.hstack([z, np.zeros((2, len(FEATURES) - 3))])
    n = np.full(z.shape, MIN_FEATURE_OBS)
    n[1, 0] = MIN_FEATURE_OBS - 1
    x, caps = prepare(["A", "B"], z, n)
    assert np.isnan(x[0, 1]) and np.isnan(x[1, 0]) and x[0, 2] == Z_CAP and x[1, 2] == -Z_CAP
    assert [c["symbol"] for c in caps] == ["A", "B"]
