"""
L1 normality through the platform: MarketStore in, residuals + JSON model
state out; only gate-passed days are learned; Normality Explorer view.
Synthetic market data (generated in tests/test_normality_phase_c.py).
"""
import importlib.util
from datetime import date

import numpy as np
import pandas as pd
import pytest

from app.ingest.state import IngestState
from app.platform.profile import build_platform
from app.services import normality_service as ns
from tests.test_normality_phase_c import Market, trading_days

DAYS = trading_days(date(2025, 3, 3), 45)
BAD = DAYS[30]


@pytest.fixture
def platform(tmp_path):
    p = build_platform("laptop", data_dir=str(tmp_path / "data"))
    mkt, state = Market(seed=4), IngestState(p.data_dir)
    for d in DAYS:
        dd = mkt.day(d)
        cm = pd.DataFrame({"symbol": dd.symbols, "series": "EQ", "isin": "X", "open": dd.close, "high": dd.high,
                           "low": dd.low, "close": dd.close, "volume": dd.volume.astype("int64"),
                           "turnover": dd.turnover})
        dl = pd.DataFrame({"symbol": dd.symbols, "series": "EQ", "delivery_pct": dd.delivery_pct})
        passed = d != BAD
        if passed:
            p.market_store.write("cm_bhavcopy", d, cm)
            p.market_store.write("delivery", d, dl)
        for src in ("cm_bhavcopy", "delivery"):
            state.record_gate(d, src, passed, len(cm), [])
    yield p
    p.job_runner.shutdown()


def test_learns_only_gate_passed_days_and_is_resumable(platform):
    out = ns.run_normality(platform, DAYS[0], DAYS[-1])
    assert out["days_learned"] == len(DAYS) - 1 and out["state_version"] == 1
    stored = platform.market_store.dates(ns.DATASET)
    assert BAD not in stored and len(stored) == len(DAYS) - 1
    again = ns.run_normality(platform, DAYS[0], DAYS[-1])
    assert again["days_learned"] == 0 and again["state_version"] is None
    st = platform.model_store.load(ns.MODEL_NAME)
    assert st["last_day"] == DAYS[-1].isoformat() and st["quarantine"] is True


def test_residuals_table_has_every_feature_z_and_peer_z(platform):
    ns.run_normality(platform, DAYS[0], DAYS[-1])
    df = platform.market_store.read(ns.DATASET, DAYS[-1], DAYS[-1])
    from app.nirikshak_ai.normality import FEATURES
    for f in FEATURES:
        assert {f, f + "_mu", f + "_scale", f + "_z", f + "_pz"} <= set(df.columns)
    assert len(df) == 60 and df["log_volume_z"].notna().all() and df["regime"].iloc[0]
    assert df["oi_change_z"].isna().all()          # no F&O data stored → honestly empty


def test_explorer_data(platform):
    ns.run_normality(platform, DAYS[0], DAYS[-1])
    d = ns.explorer_data(platform, "g1s03")
    assert d["found"] and d["symbol"] == "G1S03" and len(d["days"]) == len(DAYS) - 1
    assert len(d["close"]) == len(d["series"]["log_volume"]["mu"]) == len(d["days"])
    assert {r["feature"] for r in d["latest"]["residuals"]} == {ns.LABELS.get(f, f) for f in ns.FEATURES}
    assert not ns.explorer_data(platform, "NOPE")["found"]


def test_explorer_on_empty_store_says_so(tmp_path):
    p = build_platform("laptop", data_dir=str(tmp_path / "empty"))
    d = ns.explorer_data(p, "RELIANCE")
    assert not d["found"] and "No residuals yet" in d["message"]
    p.job_runner.shutdown()


def test_build_day_data_uses_near_month_future_for_basis(platform):
    d = DAYS[-1]
    fo = pd.DataFrame({"instrument": ["STF", "STF", "STO"], "symbol": ["G0S00"] * 3,
                       "expiry": ["2025-05-29", "2025-04-24", "2025-04-24"], "strike": [np.nan, np.nan, 100.0],
                       "option_type": ["", "", "CE"], "close": [103.0, 102.0, 5.0], "underlying": [100.0] * 3,
                       "oi": [1000.0, 2000.0, 50.0], "oi_change": [0.0, 200.0, 5.0]})
    platform.market_store.write("fo_bhavcopy", d, fo)
    dd = ns.build_day_data(platform.market_store, d)
    i = dd.symbols.index("G0S00")
    assert dd.basis[i] == pytest.approx(0.02) and dd.oi_change[i] == pytest.approx(0.1)
    assert np.isnan(dd.basis[dd.symbols.index("G0S01")])


# ── desktop view ──────────────────────────────────────────────────────────────

qt = pytest.mark.skipif(importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pytestqt") is None,
                        reason="PySide6 / pytest-qt not installed (requirements-desktop.txt)")


@qt
def test_normality_explorer_view(qtbot, platform, monkeypatch):
    import app.platform.profile as prof
    from desktop.views.normality import NormalityView

    monkeypatch.setattr(prof, "_shared", platform)

    class Ctx:
        def run_task(self, fn, on_result):
            on_result(fn())

    v = NormalityView(Ctx())
    qtbot.addWidget(v)
    assert not hasattr(v, "learn_btn")                 # learning only happens in the governed daily cycle
    ns.run_normality(platform, DAYS[0], DAYS[-1])
    v.symbol.setText("G2S10")
    v.refresh()
    assert v.model.rowCount() == len(ns.FEATURES)
    assert "Market regime" in v.info.text() and v.peers.text().startswith("Peer group")
    assert all(len(p.listDataItems()) == 3 for p in v.plots.values())   # value + 2 band lines
    v.symbol.setText("NOPE")
    v.refresh()
    assert "no residuals" in v.info.text() and v.model.rowCount() == 0
