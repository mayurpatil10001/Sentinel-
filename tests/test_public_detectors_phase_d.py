"""
tests/test_public_detectors_phase_d.py
======================================
Architecture Phase D: the five public-data (T1) detectors. Each fires on
its _trigger fixture and not on its _normal fixture (demo/sample_data/,
synthetic); pump-lifecycle state persists across days in the KB; and the
noise test keeps the false-alert rate within the ≤5 % budget.
"""
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.detection import pump_lifecycle, threshold_registry as reg
from app.detection.bulk_deal_roundtrip import detect_bulk_deal_roundtrips
from app.detection.circuit_streaks import detect_circuit_streak
from app.detection.pre_announcement import detect_pre_announcement
from app.detection.volume_delivery_divergence import detect_volume_delivery_divergence

SAMPLES = Path(__file__).resolve().parent.parent / "demo" / "sample_data"
D = date.fromisoformat


def load(name, scenario):
    data = json.loads((SAMPLES / f"{name}_{scenario}.json").read_text(encoding="utf-8"))
    assert data["meta"]["sample_data"] is True and data["meta"]["synthetic"] is True
    return data["input"]


def run_vdd(inp):
    return detect_volume_delivery_divergence([{**r, "day": D(r["day"])} for r in inp["rows"]])


def run_bulk(inp):
    return detect_bulk_deal_roundtrips([{**d, "day": D(d["day"])} for d in inp["deals"]], D(inp["as_of"]))


def run_pump(inp):
    st, sigs = pump_lifecycle.new_state(), []
    for obs in inp["history"]:
        st, s = pump_lifecycle.step(inp["symbol"], st, {**obs, "day": D(obs["day"])}, inp["median_turnover_cr"])
        sigs += [s] if s else []
    return sigs


def run_circuit(inp):
    s = detect_circuit_streak(inp["symbol"], [{**r, "day": D(r["day"])} for r in inp["history"]],
                              inp["median_turnover_cr"], inp["peer_upper_circuit_rate"])
    return [s] if s else []


def run_preann(inp):
    idx = [D(d) for d in inp["days"]]
    return detect_pre_announcement(inp["symbol"], pd.Series(inp["stock_ret"], index=idx),
                                   pd.Series(inp["market_ret"], index=idx), pd.Series(inp["volume_z"], index=idx),
                                   [{**a, "day": D(a["day"])} for a in inp["announcements"]])


RUNNERS = {"volume_delivery_divergence": run_vdd, "bulk_deal_roundtrip": run_bulk, "pump_lifecycle": run_pump,
           "circuit_streak": run_circuit, "pre_announcement": run_preann}


@pytest.mark.parametrize("name", RUNNERS)
def test_fires_on_trigger_not_on_normal(name):
    assert RUNNERS[name](load(name, "normal")) == []
    sigs = RUNNERS[name](load(name, "trigger"))
    assert len(sigs) == 1
    s = sigs[0]
    assert s.detector == name and 0 < s.score <= 1 and s.severity in ("low", "medium", "high")
    assert "not proof" in s.explanation and len(s.explanation) > 80


def test_explanations_are_specific():
    assert "WASHCO" in run_vdd(load("volume_delivery_divergence", "trigger"))[0].explanation
    rt = run_bulk(load("bulk_deal_roundtrip", "trigger"))[0]
    assert "ALPHA TRADING LLP" in rt.explanation and rt.evidence["gap_days"] == 4   # "L.L.P." normalised
    p = run_pump(load("pump_lifecycle", "trigger"))[0]
    assert "entered MARKUP" in p.explanation and "after 8 day(s) of accumulation" in p.explanation
    assert p.evidence["previous_state"] == "accumulation"
    c = run_circuit(load("circuit_streak", "trigger"))[0]
    assert c.evidence["upper_circuit_days"] and "4 upper circuits" in c.explanation
    pa = run_preann(load("pre_announcement", "trigger"))[0]
    assert "Financial Result" in pa.explanation and pa.evidence["car"] > 0.05 and "95% CI" in pa.explanation


def test_pump_state_machine_full_lifecycle_and_timeout():
    st = pump_lifecycle.new_state()
    day = date(2026, 1, 1)
    seq = ([{"log_volume_pz": 2.0, "delivery_pct_pz": 0.5, "log_return_pz": 0.2}] * 3
           + [{"log_volume_pz": 3.0, "delivery_pct_pz": 0.1, "log_return_pz": 2.5}] * 2
           + [{"log_volume_pz": 2.5, "delivery_pct_pz": -1.5, "log_return_pz": 0.5}]
           + [{"log_volume_pz": 1.0, "delivery_pct_pz": -0.5, "log_return_pz": -2.5}]
           + [{"log_volume_pz": 0.2, "delivery_pct_pz": 0.0, "log_return_pz": 0.0}] * 5)
    states = []
    for obs in seq:
        day += timedelta(days=1)
        st, _ = pump_lifecycle.step("X", st, {**obs, "day": day}, 1.0)
        states.append(st["state"])
    assert states[:3] == ["dormant", "dormant", "accumulation"]
    assert "markup" in states and "distribution" in states and "collapse" in states and states[-1] == "dormant"
    # liquid instruments aren't tracked
    st2, sig = pump_lifecycle.step("BIG", pump_lifecycle.new_state(),
                                   {**seq[0], "day": day}, reg.get("pump_illiquid_turnover_cr") + 1)
    assert st2["state"] == "dormant" and sig is None
    # no progress → back to dormant after the timeout
    st3 = {"state": "accumulation", "since": "2026-01-01", "days_in_state": reg.get("pump_timeout_days"), "recent": []}
    st3, _ = pump_lifecycle.step("Y", st3, {"day": day, "log_volume_pz": 0.0}, 1.0)
    assert st3["state"] == "dormant"
    assert "accumulation for 3 day(s)" in pump_lifecycle.describe("X", {"state": "accumulation", "days_in_state": 3,
                                                                       "since": "2026-01-02"})


def test_service_keeps_pump_state_in_kb_across_runs(tmp_path):
    from app.platform.profile import build_platform
    from app.services.public_detection_service import PUMP_KB, run_public_detectors

    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    inp = load("pump_lifecycle", "trigger")
    signals = []
    for i, obs in enumerate(inp["history"]):
        d = D(obs["day"])
        turnover = 0.8e7
        p.market_store.write("cm_bhavcopy", d, pd.DataFrame({
            "symbol": ["TINYPUMP"], "series": ["EQ"], "isin": ["X"], "open": [obs["close"]], "high": [obs["high"]],
            "low": [obs["low"]], "close": [obs["close"]], "volume": [1000], "turnover": [turnover]}))
        p.market_store.write("residuals", d, pd.DataFrame({
            "symbol": ["TINYPUMP"], "peer_group": [-1], "log_return_pz": [obs["log_return_pz"]],
            "log_volume_pz": [obs["log_volume_pz"]], "delivery_pct_pz": [obs["delivery_pct_pz"]],
            "delivery_pct": [40.0], "delivery_pct_mu": [40.0], "log_volume": [7.0], "log_return": [0.0]}))
        out = run_public_detectors(p, d)
        signals += [s for s in out["signals"] if s["detector"] == "pump_lifecycle"]
        if i == 25:
            again = run_public_detectors(p, d)          # re-running a day doesn't step the machine twice
            assert p.model_store.load(PUMP_KB)["instruments"]["TINYPUMP"]["state"] == "accumulation"
            assert [s for s in again["signals"] if s["detector"] == "pump_lifecycle"] == []
    assert len(signals) == 1 and signals[0]["evidence"]["state"] == "markup"
    kb = p.model_store.load(PUMP_KB)
    assert kb["last_day"] == inp["history"][-1]["day"] and len(p.model_store.versions(PUMP_KB)) == 40
    p.job_runner.shutdown()


def test_registry_entries_are_unvalidated_heuristics():
    for name in ("vdd_volume_z", "bulk_roundtrip_days", "pump_markup_return_z_sum", "circuit_streak_min_hits",
                 "preann_t_stat", "l1_basis_k"):
        e = reg.get_entry(name)
        assert e["basis"] == "UNVALIDATED_HEURISTIC" and e["validated"] is False and e["citation"] == "none"


def test_basis_threshold_from_l1_is_opt_in():
    from app.detection.basis_distortion import BASIS_DEVIATION_THRESHOLD, l1_basis_threshold

    assert l1_basis_threshold(float("nan")) == BASIS_DEVIATION_THRESHOLD
    assert l1_basis_threshold(0.002) == pytest.approx(reg.get("l1_basis_k") * 0.002)
    assert l1_basis_threshold(1e-6) == 0.001


# ── noise: ≤ 5 % of non-manipulated instruments may raise ANY public-data alert ──

NOISE_BUDGET = 0.05


def test_noise_false_alert_rate_within_budget():
    from app.nirikshak_ai.normality import FEATURES, NormalityEngine
    from tests.test_normality_phase_c import Market, trading_days

    mkt = Market(seed=99, n_groups=15, per_group=20)             # 300 synthetic instruments, no manipulation
    days = trading_days(date(2025, 1, 6), 150)
    eng = NormalityEngine()
    rng = np.random.default_rng(7)
    flagged = set()
    pump_st = {s: pump_lifecycle.new_state() for s in mkt.symbols}
    hist = {s: [] for s in mkt.symbols}
    rets = {s: [] for s in mkt.symbols}
    market_ret, vz_hist = [], {s: [] for s in mkt.symbols}
    j = {f: FEATURES.index(f) for f in FEATURES}
    prev_close = None
    for d in days:
        dd = mkt.day(d)
        res = eng.step(dd)
        ret_pct = (dd.close / prev_close - 1) * 100 if prev_close is not None else np.full(len(dd.close), np.nan)
        prev_close = dd.close.copy()
        rows = []
        for i, s in enumerate(res.symbols):
            row = {"symbol": s, "day": d, "log_volume_pz": res.peer_z[i, j["log_volume"]],
                   "delivery_pct_pz": res.peer_z[i, j["delivery_pct"]], "log_return_pz": res.peer_z[i, j["log_return"]],
                   "delivery_pct": dd.delivery_pct[i], "delivery_pct_mu": res.baseline[i, j["delivery_pct"]],
                   "ret_pct": ret_pct[i], "close": dd.close[i], "high": dd.high[i], "low": dd.low[i]}
            rows.append(row)
            pump_st[s], sig = pump_lifecycle.step(s, pump_st[s], row, 1.0)   # every instrument treated as illiquid
            if sig:
                flagged.add(s)
            hist[s].append(row)
            rets[s].append(np.log(dd.close[i] / (dd.close[i] / (1 + ret_pct[i] / 100))) if np.isfinite(ret_pct[i])
                           else np.nan)
            vz_hist[s].append(row["log_volume_pz"])
            c = detect_circuit_streak(s, hist[s][-10:], 1.0, 0.0)
            if c:
                flagged.add(s)
        flagged |= {x.symbol for x in detect_volume_delivery_divergence(rows)}
        last = np.array([rets[s][-1] for s in mkt.symbols], dtype=float)
        market_ret.append(float(np.median(last[np.isfinite(last)])) if np.isfinite(last).any() else np.nan)

    # bulk deals: 120 funds, each a consistent buyer or seller, plus rare genuine re-balancing a week+ apart
    deals = []
    for k in range(400):
        sym = mkt.symbols[int(rng.integers(len(mkt.symbols)))]
        fund = int(rng.integers(120))
        deals.append({"day": days[int(rng.integers(len(days)))], "symbol": sym, "client_name": f"FUND {fund} LTD",
                      "side": "BUY" if fund % 2 else "SELL", "quantity": int(rng.integers(1e5, 1e6)), "price": 100.0})
    for d in days:
        flagged |= {x.symbol for x in detect_bulk_deal_roundtrips(deals, d)}

    # one price-sensitive announcement per instrument at a random day (no pre-drift)
    idx = days[1:]
    mser = pd.Series(market_ret[1:], index=idx)
    for s in mkt.symbols:
        ann_day = idx[int(rng.integers(130, len(idx)))]
        sig = detect_pre_announcement(s, pd.Series(rets[s][1:], index=idx), mser, pd.Series(vz_hist[s][1:], index=idx),
                                      [{"day": ann_day, "category": "Financial Result Updates"}])
        if sig:
            flagged.add(s)

    rate = len(flagged) / len(mkt.symbols)
    print(f"public-data noise false-alert rate: {rate:.1%} ({len(flagged)} of {len(mkt.symbols)} synthetic instruments)")
    assert rate <= NOISE_BUDGET, (f"public-data false-alert rate {rate:.1%} exceeds {NOISE_BUDGET:.0%} "
                                  f"({sorted(flagged)[:10]}). Do NOT raise the budget — fix the detector.")
