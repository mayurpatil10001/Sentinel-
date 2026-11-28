"""
The NumPy event-study statistics match the statsmodels/SciPy results
recorded before the switch (tests/fixtures/event_study_reference.json), and
SciPy itself where it is installed (test-only dependency).
"""
import json
from datetime import date
from pathlib import Path

import numpy as np
import pytest

from app.harm_estimation import _stats
from app.harm_estimation.event_study import compute_abnormal_returns, compute_car, fit_market_model
from tools.record_event_study_reference import cases

REF = json.loads((Path(__file__).parent / "fixtures" / "event_study_reference.json").read_text())["cases"]


@pytest.mark.parametrize("name,stock,market", list(cases()), ids=[c[0] for c in cases()])
def test_same_numbers_as_statsmodels_scipy(name, stock, market):
    r = REF[name]
    e = [d for d in stock.index if date.fromisoformat(r["estimation"][0]) <= d <= date.fromisoformat(r["estimation"][1])]
    w = [d for d in stock.index if date.fromisoformat(r["window"][0]) <= d <= date.fromisoformat(r["window"][1])]
    model = fit_market_model(stock.loc[e], market.loc[e], len(e))
    car = compute_car(compute_abnormal_returns(stock.loc[w], market.loc[w], model), model)
    got = {"alpha": model.alpha, "beta": model.beta, "r_squared": model.r_squared,
           "residual_std": model.residual_std, "car": car.car_central, "se_car": car.se_car, "t_stat": car.t_stat,
           "p_value": car.p_value, "car_low": car.car_low, "car_high": car.car_high}
    for k, v in got.items():
        assert v == pytest.approx(r[k], rel=1e-7, abs=1e-12), k


@pytest.mark.parametrize("df", [1, 2, 5, 28, 118, 1000])
def test_t_distribution_against_scipy(df):
    stats = pytest.importorskip("scipy.stats")
    for t in (-6.0, -2.0, -0.3, 0.0, 0.7, 1.96, 3.5, 10.0):
        assert _stats.t_sf(t, df) == pytest.approx(stats.t.sf(t, df), rel=1e-9, abs=1e-15)
    for p in (0.001, 0.025, 0.5, 0.975, 0.999):
        assert _stats.t_ppf(p, df) == pytest.approx(stats.t.ppf(p, df), rel=1e-8, abs=1e-9)


def test_app_imports_no_scipy_or_statsmodels():
    import subprocess

    root = Path(__file__).resolve().parent.parent
    out = subprocess.run(["git", "grep", "-nE", r"^\s*(import|from) (scipy|statsmodels)", "--", "app"],
                         cwd=root, capture_output=True, text=True)
    assert out.stdout == "", out.stdout
