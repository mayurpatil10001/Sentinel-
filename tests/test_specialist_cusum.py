"""
L3 single-feature specialist, robust-z fusion, and CUSUM persistence features (synthetic data).
"""
import json
import math
from datetime import date

import numpy as np
import pytest

from app.nirikshak_ai.anomaly.engine import _robust_z, _tail_to_z, specialist
from app.nirikshak_ai.anomaly.inputs import L3_FEATURES, Z_CAP
from app.nirikshak_ai.normality import FEATURES
from app.nirikshak_ai.normality.cusum import H_DECISION, NAMES, Cusum

LV, DP, LR = FEATURES.index("log_volume"), FEATURES.index("delivery_pct"), FEATURES.index("log_return")


def test_specialist_bonferroni():
    x = np.zeros((3, len(FEATURES)))
    x[0, 6] = 6.0                                     # one extreme feature, 7 observed
    x[1, :] = np.nan
    x[1, 6] = 6.0                                     # same z, only 1 observed → no correction
    x[2, :] = np.nan                                  # nothing observed
    z, drv = specialist(x)
    p0 = min(1.0, 7 * math.erfc(6 / math.sqrt(2)))
    assert math.erfc(z[0] / math.sqrt(2)) == pytest.approx(p0, rel=1e-6)
    assert z[1] == pytest.approx(6.0, abs=1e-6) and z[0] < z[1]
    assert drv[0] == 6 and np.isnan(z[2])
    assert _tail_to_z(np.array([1.0]))[0] == pytest.approx(0.0, abs=1e-9)


def test_robust_z_is_daily_and_capped():
    v = np.r_[np.random.default_rng(0).normal(0, 1, 500), 1e6, np.nan]
    r = _robust_z(v)
    assert abs(np.nanmedian(r)) < 0.1 and r[-2] == Z_CAP and np.isnan(r[-1])


def test_final_score_takes_the_specialist_and_names_it():
    from app.nirikshak_ai.daily_loop import Brain
    from tests.test_normality_phase_c import Market, trading_days

    rng, mkt, brain = np.random.default_rng(0), Market(seed=3), Brain(fusion="coverage_robust_z")
    days = trading_days(date(2025, 1, 6), 70)
    fo = 20
    for d in days[:69]:
        dd = mkt.day(d)
        dd.basis[:fo] = 0.004 + rng.normal(0, 0.0005, fo)
        brain.step(dd)
    dd = mkt.day(days[69])
    dd.basis[:fo] = 0.004 + rng.normal(0, 0.0005, fo)
    dd.basis[3] = 0.004 + 0.02                        # one instrument, one feature: basis +2 % (z hits the cap)
    s = brain.step(dd)
    i = 3
    assert s.l3.winner[i] == "specialist" and s.l3.driver[i] == "basis"
    assert i in np.argsort(-np.nan_to_num(s.l3.anomaly_score, nan=-1))[:3]       # not diluted any more
    assert s.l3.anomaly_score[i] > 9
    assert s.l3.anomaly_z[i] > 3


def test_cusum_fires_resets_and_keeps_state_on_missing():
    c = Cusum()
    z = np.zeros((1, len(FEATURES)))
    vals = []
    for t in range(12):
        z[0, LV] = 1.5 if t < 8 else 0.0              # persistent +1.5σ volume, then back to normal
        z[0, DP] = -1.0
        v, _ = c.update(["X"], z)
        vals.append(v[0, NAMES.index("cusum_volume_up")])
    assert vals[4] == pytest.approx(5.0) and c.fired[0, 0] is not None
    assert vals[8] == 0.0                              # reset: fired and the residual returned to normal
    assert vals[7] > H_DECISION
    z[0, :] = np.nan
    v, n = c.update(["X"], z)                         # missing residual: no value, state unchanged
    assert np.isnan(v).all() and n[0, 0] == 12
    c2 = Cusum()
    c2.load_state_dict(json.loads(json.dumps(c.state_dict())))
    assert np.array_equal(c2.s, c.s) and np.array_equal(c2.fired, c.fired)


def test_cusum_features_reach_l3_after_warm_up():
    from app.nirikshak_ai.daily_loop import Brain
    from tests.test_normality_phase_c import Market, trading_days

    mkt, brain = Market(seed=2), Brain(fusion="coverage_robust_z")
    cj = [L3_FEATURES.index(n) for n in NAMES]
    for k, d in enumerate(trading_days(date(2025, 1, 6), 45)):
        s = brain.step(mkt.day(d))
        if k < 25:                                    # L1 residuals start ~day 10, CUSUM needs 20 of them
            assert (s.l3.attribution[:, cj] == 0).all()
    assert np.isfinite(s.l1.cusum).all() and (s.l1.cusum_n >= 20).all()
    assert len(brain.state_dict()["l1"]["cusum"]["s"]) == 60


def test_pump_lifecycle_uses_cusum_evidence():
    from datetime import timedelta

    from app.detection import pump_lifecycle

    st = pump_lifecycle.new_state()
    d = date(2026, 1, 1)
    st, _ = pump_lifecycle.step("X", st, {"day": d, "log_volume_pz": 1.0, "delivery_pct_pz": -0.5,
                                         "log_return_pz": 0.2, "cusum_volume_up": H_DECISION + 1,
                                         "cusum_return_up": 0.5}, 1.0)
    assert st["state"] == "accumulation"              # persistent volume with a quiet price
    st, sig = pump_lifecycle.step("X", st, {"day": d + timedelta(days=1), "log_volume_pz": 2.5,
                                           "delivery_pct_pz": 0.0, "log_return_pz": 1.0,
                                           "cusum_volume_up": 9.0, "cusum_return_up": H_DECISION + 0.5}, 1.0)
    assert st["state"] == "markup" and sig and "persistence (CUSUM)" in sig.explanation
    assert sig.evidence["cusum_return_up"] == H_DECISION + 0.5
