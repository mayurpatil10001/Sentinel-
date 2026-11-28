"""
Record event-study results computed with the ORIGINAL statsmodels/SciPy
implementation, as the reference the NumPy re-implementation is checked
against (tests/test_event_study_numpy.py). Run once, before the switch:

    python tools/record_event_study_reference.py
"""
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from app.harm_estimation.event_study import compute_abnormal_returns, compute_car, fit_market_model

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "event_study_reference.json"


def cases():
    for scenario in ("normal", "trigger"):
        d = json.loads((ROOT / "demo" / "sample_data" / f"pre_announcement_{scenario}.json").read_text())["input"]
        idx = [date.fromisoformat(x) for x in d["days"]]
        yield f"pre_announcement_{scenario}", pd.Series(d["stock_ret"], index=idx), pd.Series(d["market_ret"], index=idx)
    for seed, (beta, noise, est) in enumerate([(0.8, 0.01, 120), (1.5, 0.03, 150), (0.1, 0.002, 200), (1.0, 0.02, 250)]):
        rng = np.random.default_rng(seed)
        n = est + 10
        idx = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
        m = rng.normal(0.0005, 0.01, n)
        s = 0.0003 + beta * m + rng.normal(0, noise, n)
        s[-10:] += rng.normal(0.004, 0.002, 10)
        yield f"synthetic_{seed}", pd.Series(s, index=idx), pd.Series(m, index=idx)


def main():
    out = {}
    for name, s, m in cases():
        est = len(s) - 10 if name.startswith("synthetic") else 120
        e_idx, w_idx = s.index[-(est + 10):-10], s.index[-10:]
        if name.startswith("pre_announcement"):
            e_idx, w_idx = s.index[-(est + 6):-6], s.index[-6:-1]
        model = fit_market_model(s.loc[e_idx], m.loc[e_idx], est)
        car = compute_car(compute_abnormal_returns(s.loc[w_idx], m.loc[w_idx], model), model)
        out[name] = {"estimation": [d.isoformat() for d in (e_idx[0], e_idx[-1])],
                     "window": [d.isoformat() for d in (w_idx[0], w_idx[-1])],
                     "alpha": model.alpha, "beta": model.beta, "r_squared": model.r_squared,
                     "residual_std": model.residual_std, "car": car.car_central, "se_car": car.se_car,
                     "t_stat": car.t_stat, "p_value": car.p_value, "car_low": car.car_low, "car_high": car.car_high}
    OUT.write_text(json.dumps({"recorded_with": "statsmodels OLS + scipy.stats.t (before the NumPy switch)",
                               "cases": out}, indent=1), encoding="utf-8")
    print("wrote", OUT, len(out), "cases")


if __name__ == "__main__":
    main()
