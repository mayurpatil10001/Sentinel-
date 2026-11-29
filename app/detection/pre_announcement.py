"""
Pre-announcement abnormal returns (architecture L2 #5): abnormal return or
volume in the N trading days BEFORE a price-sensitive corporate
announcement — a public proxy for trading on unpublished information.

Reuses app/harm_estimation/event_study.py (market model, CAR with Brown &
Warner variance). Input: the instrument's and the market's daily returns
(date-indexed pandas Series), daily log-volume z vs peers, and its
announcements (dicts: day, category).
"""
from __future__ import annotations

import pandas as pd

from app.detection import near_miss
from app.detection import threshold_registry as reg
from app.detection.public_common import PUBLIC_DATA_NOTE, PublicSignal, clamp01, finite, severity

NAME = "pre_announcement"
# NSE announcement categories ("desc") treated as price-sensitive. Matched case-insensitively as substrings.
PRICE_SENSITIVE = ("financial result", "outcome of board meeting", "acquisition", "amalgamation", "merger",
                   "buy back", "buyback", "takeover", "open offer", "delisting", "scheme of arrangement",
                   "credit rating", "award of order", "bagging", "receipt of order")


def is_price_sensitive(category: str) -> bool:
    c = str(category or "").lower()
    return any(k in c for k in PRICE_SENSITIVE)


def detect_pre_announcement(symbol: str, stock_ret: pd.Series, market_ret: pd.Series, volume_z: pd.Series,
                            announcements: list[dict], segment: str = None) -> list[PublicSignal]:
    from app.harm_estimation.event_study import compute_abnormal_returns, compute_car, fit_market_model

    n, est = reg.get("preann_window_days"), reg.get("preann_estimation_days")
    t_min, vz_min = reg.get("preann_t_stat", segment), reg.get("preann_volume_z", segment)
    days = list(stock_ret.index)
    out, seen = [], set()
    for a in sorted(announcements, key=lambda a: a["day"]):
        if not is_price_sensitive(a.get("category")) or a["day"] in seen:
            continue
        before = [d for d in days if d < a["day"]]
        if len(before) < n + est:
            continue
        seen.add(a["day"])
        window, estimation = before[-n:], before[-(n + est):-n]
        try:
            model = fit_market_model(stock_ret.loc[estimation], market_ret.loc[estimation], est)
            ar = compute_abnormal_returns(stock_ret.loc[window], market_ret.loc[window], model)
            car = compute_car(ar, model)
        except Exception:      # degenerate inputs (flat series etc.) → no judgement
            continue
        vz = volume_z.reindex(window).dropna()
        mean_vz = float(vz.mean()) if len(vz) else float("nan")
        by_return = finite(car.t_stat) and car.t_stat >= t_min
        by_volume = finite(mean_vz) and mean_vz >= vz_min and car.car_central > 0
        if not (by_return or by_volume):
            if finite(car.t_stat) and car.t_stat > 0:
                near_miss.record(NAME, "preann_t_stat", car.t_stat, t_min, a["day"],
                                 {"car_t_stat": float(car.t_stat), "category": a.get("category")},
                                 symbol=symbol, segment=segment)
            continue
        score = clamp01(0.35 + 0.1 * max(0.0, car.t_stat - t_min) + (0.15 if by_volume else 0.0)
                        + (0.15 if by_return else 0.0))
        expl = (f"{symbol}: in the {n} trading days before the '{a.get('category')}' announcement of {a['day']}, "
                f"the cumulative abnormal return was {car.car_central:+.1%} (95% CI {car.car_low:+.1%} to "
                f"{car.car_high:+.1%}, t = {car.t_stat:.1f})"
                + (f" and volume averaged {mean_vz:.1f}σ above usual versus peers" if finite(mean_vz) else "")
                + f". The move came before the information was public. {PUBLIC_DATA_NOTE}")
        out.append(PublicSignal(NAME, symbol, a["day"], score, severity(score), expl,
                                {"announcement_day": a["day"].isoformat(), "category": a.get("category"),
                                 "car": car.car_central, "car_low": car.car_low, "car_high": car.car_high,
                                 "t_stat": car.t_stat, "mean_volume_z": mean_vz,
                                 "window": [d.isoformat() for d in window]}))
    return out
