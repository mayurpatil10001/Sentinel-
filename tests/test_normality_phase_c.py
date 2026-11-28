"""
tests/test_normality_phase_c.py
===============================
Architecture Phase C: L1 normality layer on a synthetic market (labelled
synthetic: generated here, three factor groups of 20 instruments).
"""
import json
from datetime import date, timedelta

import numpy as np
import pytest

from app.nirikshak_ai.normality import FEATURES, DayData, NormalityEngine
from app.nirikshak_ai.normality.seasonality import Seasonality

LR, LV = FEATURES.index("log_return"), FEATURES.index("log_volume")


def trading_days(start: date, n: int) -> list:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


class Market:
    """60 synthetic instruments, 3 factor groups; deterministic per seed."""

    def __init__(self, seed=1, n_groups=3, per_group=20):
        self.rng = np.random.default_rng(seed)
        self.symbols = [f"G{g}S{i:02d}" for g in range(n_groups) for i in range(per_group)]
        self.groups = np.repeat(np.arange(n_groups), per_group)
        self.close = np.full(len(self.symbols), 100.0)
        self.base_vol = self.rng.uniform(1e5, 1e6, len(self.symbols))

    def day(self, d, shock_ret=0.0, vol_mult=None, ret_add=None, vol_logadd=None) -> DayData:
        n = len(self.symbols)
        f = self.rng.normal(0, 0.01, self.groups.max() + 1)[self.groups]
        r = 0.004 * self.rng.normal() + f + self.rng.normal(0, 0.006, n) + shock_ret
        if ret_add is not None:
            r = r + ret_add
        self.close = self.close * np.exp(r)
        lv = np.log(self.base_vol) + self.rng.normal(0, 0.2, n)
        if vol_mult is not None:
            lv = lv + np.log(vol_mult)
        if vol_logadd is not None:
            lv = lv + vol_logadd
        vol = np.exp(lv)
        spread = np.abs(self.rng.normal(0.015, 0.004, n))
        return DayData(d, list(self.symbols), close=self.close.copy(), high=self.close * (1 + spread / 2),
                       low=self.close * (1 - spread / 2), volume=vol, turnover=vol * self.close,
                       delivery_pct=np.clip(self.rng.normal(45, 5, n), 1, 100))


def run(engine, market, days, **kw):
    return [engine.step(market.day(d, **kw)) for d in days]


# ── acceptance ────────────────────────────────────────────────────────────────

def test_market_wide_shock_peer_residuals_stay_small_while_raw_z_spikes():
    eng, mkt = NormalityEngine(), Market()
    days = trading_days(date(2025, 1, 6), 101)
    run(eng, mkt, days[:100])
    res = eng.step(mkt.day(days[100], shock_ret=0.08, vol_mult=3.0))
    raw = res.z[:, LR]
    peer = res.peer_z[:, LR]
    assert np.median(raw) > 4                       # every stock's own return z spikes
    assert np.median(np.abs(peer)) < 1.5            # but vs peers it's an ordinary day
    assert np.median(res.z[:, LV]) > 3 and np.median(np.abs(res.peer_z[:, LV])) < 1.5


@pytest.mark.parametrize("quarantine_on", [True, False])
def test_slow_pump_stays_anomalous_only_with_quarantine(quarantine_on):
    eng, mkt = NormalityEngine(quarantine_enabled=quarantine_on), Market(seed=3)
    days = trading_days(date(2025, 1, 6), 140)
    run(eng, mkt, days[:60])
    p = mkt.symbols.index("G0S05")
    for k, d in enumerate(days[60:], start=1):      # volume up 3 %/day, compounding, for 80 days
        add = np.zeros(len(mkt.symbols))
        add[p] = 0.03 * k
        res = eng.step(mkt.day(d, vol_logadd=add))
    z_end = res.peer_z[p, LV]
    if quarantine_on:
        assert z_end > 4, f"pump faded into normal despite quarantine (z={z_end:.2f})"
    else:
        assert z_end < 2.5, f"without quarantine the pump should look normal (z={z_end:.2f})"


def test_same_input_gives_same_state_and_json_roundtrip_continues_identically():
    days = trading_days(date(2025, 1, 6), 80)

    def full():
        e, m = NormalityEngine(), Market(seed=5)
        out = run(e, m, days)
        return e, out

    e1, out1 = full()
    e2, out2 = full()
    s1, s2 = json.dumps(e1.state_dict(), sort_keys=True), json.dumps(e2.state_dict(), sort_keys=True)
    assert s1 == s2                                 # deterministic, and plain JSON

    m = Market(seed=5)
    a = NormalityEngine()
    run(a, m, days[:50])
    b = NormalityEngine()
    b.load_state_dict(json.loads(json.dumps(a.state_dict())))
    tail = run(b, m, days[50:])
    np.testing.assert_array_equal(np.nan_to_num(tail[-1].peer_z, nan=-99), np.nan_to_num(out1[-1].peer_z, nan=-99))
    assert json.dumps(b.state_dict(), sort_keys=True) == s1


# ── components ────────────────────────────────────────────────────────────────

def test_k_medoids_recovers_factor_groups():
    eng, mkt = NormalityEngine(peer_k=3), Market(seed=11)
    run(eng, mkt, trading_days(date(2025, 1, 6), 90))
    g = np.array([eng.peers.group[eng.peers._index[s]] for s in mkt.symbols])
    purity = sum(np.bincount(g[mkt.groups == k]).max() for k in range(3)) / len(g)
    assert purity >= 0.9 and len(set(g)) == 3
    assert set(eng.peers.peers_of("G1S00")) <= {s for s in mkt.symbols if s.startswith("G1")} | set()


def test_regime_online_kmeans_names_clearly_separated_states():
    from app.nirikshak_ai.normality.regime import WARMING_UP, RegimeModel

    rng = np.random.default_rng(0)
    # [breadth, index_ret, dispersion, log turnover]
    states = {"calm": [0.5, 0.0, 0.006, 22.0], "volatile": [0.5, 0.0, 0.030, 22.0],
              "trending": [0.85, 0.02, 0.008, 22.0], "event": [0.5, 0.0, 0.008, 23.0]}
    m = RegimeModel(warmup=20)
    order = list(states)
    seq = [order[i % 4] for i in range(200)]
    got = []
    for s in seq:
        x = np.array(states[s]) * (1 + rng.normal(0, 0.03, 4))
        got.append((s, m.label(x)))
        m.update(x)
    assert got[0][1] == WARMING_UP
    late = got[100:]
    assert np.mean([truth == label for truth, label in late]) > 0.9
    m2 = RegimeModel()
    m2.load_state_dict(json.loads(json.dumps(m.state_dict())))
    assert m2.label(np.array(states["volatile"])) == "volatile"


def test_engine_reports_a_regime_label_daily():
    eng, mkt = NormalityEngine(), Market(seed=2)
    labels = [r.regime for r in run(eng, mkt, trading_days(date(2025, 1, 6), 40))]
    assert labels[0] == "warming up" and set(labels[-10:]) <= {"calm", "volatile", "trending", "event"}


def test_calendar_keys_are_config_driven():
    s = Seasonality({"expiry_weekday": [{"from": "2000-01-01", "weekday": 3},
                                        {"from": "2025-09-01", "weekday": 1}],
                     "holidays": ["2025-10-02"], "results_months": [5]})
    assert s.key(date(2025, 1, 30)) == "expiry_day"          # last Thursday
    assert s.key(date(2025, 9, 30)) == "expiry_day"          # last Tuesday after the rule change
    assert s.key(date(2025, 10, 1)) == "pre_holiday"
    assert s.key(date(2025, 5, 14)) == "results_season"
    assert s.key(date(2025, 6, 11)) == "weekday_2"


def test_warm_up_scores_are_nan_not_zero():
    eng, mkt = NormalityEngine(min_obs=10), Market()
    res = run(eng, mkt, trading_days(date(2025, 1, 6), 5))
    assert np.isnan(res[-1].z).all()                         # no score until 10 observations
    with pytest.raises(ValueError, match="in order"):
        eng.step(mkt.day(date(2025, 1, 6)))


def test_scale_bias_constant():
    """quarantine.SCALE_BIAS is what the weighting does to the scale of pure N(0,1) noise."""
    from app.nirikshak_ai.normality.quarantine import PERSISTENCE_B, PERSISTENCE_SD, SCALE_BIAS

    rng = np.random.default_rng(0)
    z = rng.standard_normal(400_000)
    q = np.empty_like(z)
    e = 0.0
    for i, x in enumerate(z):
        e = (1 - PERSISTENCE_B) * e + PERSISTENCE_B * x
        q[i] = e / PERSISTENCE_SD
    a = np.maximum(np.abs(z), np.abs(q))
    w = 1 / (1 + a * a)
    assert (np.sum(w * np.abs(z)) / np.sum(w)) / np.mean(np.abs(z)) == pytest.approx(SCALE_BIAS, abs=0.002)


def test_noise_scale_is_honest():
    """After learning, pure-noise z has unit spread (no inflated tails from a biased scale)."""
    eng, mkt = NormalityEngine(), Market(seed=8, n_groups=10, per_group=20)
    zs = []
    for k, r in enumerate(run(eng, mkt, trading_days(date(2025, 1, 6), 160))):
        if k >= 60:
            zs.append(r.z[:, LV])
    z = np.concatenate(zs)
    z = z[np.isfinite(z)]
    assert 0.85 < np.std(z) < 1.15 and np.mean(np.abs(z) >= 3) < 0.01
