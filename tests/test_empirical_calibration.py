"""
Empirical calibration (L3 fusion "empirical"): per-channel pooled 60-day reference, today excluded,
p = (count ≥ value + 1) / (n + 1), final = −log10(min p × channels observed), capped; winner channel named.
"""
import json

import numpy as np
import pytest

from app.nirikshak_ai.anomaly.engine import CHANNELS, EMP_BIN, MIN_REF, REF_DAYS, AnomalyEngine
from app.nirikshak_ai.anomaly.inputs import L3_FEATURES

C = len(CHANNELS)


def engine_with_reference(values_per_day: list) -> AnomalyEngine:
    e = AnomalyEngine(fusion="empirical")
    for v in values_per_day:
        e._add_reference(v)
    return e


def test_p_value_formula_and_cap():
    rng = np.random.default_rng(0)
    ref = [np.abs(rng.normal(0, 1, (500, C))) for _ in range(4)]        # 2,000 reference values per channel
    e = engine_with_reference(ref)
    ch = np.full((3, C), np.nan)
    ch[0, 1] = 2.0                                                      # one channel observed
    ch[1, :] = 0.0
    ch[1, 3] = 9.9                                                      # beyond every reference value
    score, zeq, win = e._empirical(ch)
    pooled = np.concatenate([r[:, 1] for r in ref])
    bin_left = np.floor(2.0 / EMP_BIN) * EMP_BIN
    p = (np.sum(pooled >= bin_left) + 1) / (len(pooled) + 1)
    assert score[0] == pytest.approx(-np.log10(p), rel=1e-9) and win[0] == 1
    n = 2000
    assert score[1] == pytest.approx(min(-np.log10(1 / (n + 1) * C), np.log10(n + 1)))   # p × channels observed
    assert CHANNELS[win[1]] == CHANNELS[3] and np.isnan(score[2])
    assert zeq[0] < zeq[1]


def test_reference_excludes_today_and_keeps_60_days():
    e = AnomalyEngine(fusion="empirical")
    x = np.zeros((MIN_REF + 10, len(L3_FEATURES)))
    groups = np.zeros(len(x), dtype=np.int64)
    from datetime import date, timedelta
    r = e.step(date(2025, 1, 1), [f"S{i}" for i in range(len(x))], x, groups)
    assert np.isnan(r.anomaly_score).all() and len(e.ref) == 1            # scored against yesterday only
    for k in range(1, REF_DAYS + 5):
        e._add_reference(np.zeros((10, C)))
    assert len(e.ref) == REF_DAYS


def test_a_cusum_channel_can_win_on_its_own():
    rng = np.random.default_rng(1)
    ref = [np.abs(rng.normal(0, 1, (600, C))) * 0.5 for _ in range(3)]
    e = engine_with_reference(ref)
    ch = np.full((1, C), 0.2)
    ch[0, CHANNELS.index("cusum_volume_up")] = 8.0                       # only persistence is unusual
    score, _, win = e._empirical(ch)
    assert CHANNELS[win[0]] == "cusum_volume_up" and score[0] > 2


def test_state_roundtrip_and_winner_named_in_results():
    rng = np.random.default_rng(2)
    e = engine_with_reference([np.abs(rng.normal(0, 1, (400, C))) for _ in range(5)])
    e2 = AnomalyEngine(fusion="empirical")
    e2.load_state_dict(json.loads(json.dumps(e.state_dict())))
    ch = np.abs(rng.normal(0, 1, (5, C)))
    np.testing.assert_array_equal(e._empirical(ch)[0], e2._empirical(ch)[0])
    from datetime import date
    x = np.abs(rng.normal(0, 1, (300, len(L3_FEATURES))))
    r = e2.step(date(2025, 2, 3), [f"S{i}" for i in range(300)], x, np.zeros(300, dtype=np.int64))
    assert set(r.winner) <= set(CHANNELS) | {""} and any(r.winner)
