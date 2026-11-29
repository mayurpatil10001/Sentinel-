"""
Benchmark templates sized in the real cross-sectional spread; multi-day templates; promotion metric
(medium recall@100, pinning excluded). Synthetic market (tests/test_normality_phase_c.Market).
"""
import copy
from datetime import date

import numpy as np
import pytest

from app.nirikshak_ai.benchmark import (MULTI, NOT_FOR_PROMOTION, SINGLE, STRENGTHS, _view, medium_recall,
                                        run_benchmark, run_multiday, sized)
from app.nirikshak_ai.daily_loop import Brain
from app.nirikshak_ai.normality import FEATURES
from tests.test_normality_phase_c import Market, trading_days

DAYS = trading_days(date(2025, 1, 6), 70)


@pytest.fixture(scope="module")
def warmed():
    mkt, brain = Market(seed=5, n_groups=6, per_group=25), Brain()
    days = [mkt.day(d) for d in DAYS]
    for dd in days[:55]:
        brain.step(dd)
    return brain, days


@pytest.mark.parametrize("strength", list(STRENGTHS))
def test_injection_hits_k_times_the_real_spread(warmed, strength):
    brain, days = warmed
    dd, rows = days[55], np.arange(0, 150, 15)             # one or two per peer group, like the real sampling
    k = STRENGTHS[strength]
    inj, sig = sized(brain, dd, rows, SINGLE["volume_delivery"], k, None)
    pz, _ = _view(brain, inj, None)
    for f, sign in SINGLE["volume_delivery"].items():
        j = FEATURES.index(f)
        got = np.median(pz[rows, j])
        assert got == pytest.approx(sign * k * sig[f], rel=0.15), (f, got, sig[f])


def test_strength_ordering_and_promotion_metric(warmed):
    brain, days = warmed
    r = run_benchmark(brain, days[55], np.arange(150), seed=1)
    for t in ("pump", "volume_delivery"):
        v = r["templates"][t]
        assert v["weak"]["recall@100"] <= v["medium"]["recall@100"] <= v["strong"]["recall@100"]
    assert r["templates"]["pinning"]["note"] == NOT_FOR_PROMOTION["pinning"]
    used = [r["templates"][t]["medium"]["recall@100"] for t in r["templates"]
            if t not in NOT_FOR_PROMOTION and "medium" in r["templates"][t]]
    assert medium_recall(r, on="l3") == pytest.approx(np.mean(used))   # pinning excluded
    case = [r["templates"][t]["medium"]["case"]["recall@100"] for t in r["templates"]
            if t not in NOT_FOR_PROMOTION and "medium" in r["templates"][t]]
    assert medium_recall(r) == pytest.approx(np.mean(case))            # promotion metric: the case list


def test_multiday_templates_are_injected_into_history_and_scored_on_the_last_day(warmed):
    brain, days = warmed
    start = copy.deepcopy(brain)                                       # state before days[55]
    out = run_multiday(start, days[55:68], seed=3)
    for t in MULTI:
        v = out["templates"][t]
        assert set(v) == set(STRENGTHS)
        assert v["strong"]["median_rank"] <= v["weak"]["median_rank"]
        assert all(len(v[s]["ranks"]) == 10 for s in STRENGTHS)
    assert run_multiday(start, days[55:60], seed=3)["templates"]["pump_multiday"]["note"].startswith("needs 13")
