"""
L2 rule-detector signals the benchmark can compute on an (injected) end-of-day day, so recall is measured
on the case list analysts see, not only on the L3 ranking.

  volume_delivery_divergence  from the day's L1 peer residuals
  basis_distortion            spot = close, future = close × (1 + basis), expiry = the next monthly expiry
                              from config/calendar.yaml; the detector's own fixed threshold
  oi_manipulation             NOT runnable on end-of-day data (it needs an option chain) — not included
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import numpy as np

from app.detection.basis_distortion import detect_basis_distortion
from app.detection.volume_delivery_divergence import detect_volume_delivery_divergence
from app.nirikshak_ai.normality import FEATURES
from app.nirikshak_ai.normality.seasonality import Seasonality

NOT_RUNNABLE = {"oi_manipulation": "needs an option chain; not available in end-of-day data"}
_J = {f: i for i, f in enumerate(FEATURES)}


def next_expiry(cal: Seasonality, day):
    d = day
    for _ in range(70):
        if cal.is_expiry_day(d):
            return d
        d += timedelta(days=1)
    return day + timedelta(days=30)


def make_case_signals(calendar: dict):
    cal = Seasonality(calendar)

    def signals(dd, l1) -> list[dict]:
        out = []
        rows = [{"symbol": s, "day": dd.day, "log_volume_pz": l1.peer_z[i, _J["log_volume"]],
                 "delivery_pct_pz": l1.peer_z[i, _J["delivery_pct"]], "delivery_pct": dd.delivery_pct[i],
                 "delivery_pct_mu": l1.baseline[i, _J["delivery_pct"]], "volume": dd.volume[i]}
                for i, s in enumerate(l1.symbols)]
        out += [{"symbol": x.symbol, "score": x.score, "detector": x.detector}
                for x in detect_volume_delivery_divergence(rows)]
        expiry = next_expiry(cal, dd.day)
        when = datetime(dd.day.year, dd.day.month, dd.day.day, 10, tzinfo=timezone.utc)
        for i in np.where(np.isfinite(dd.basis) & (dd.close > 0))[0]:
            spot = float(dd.close[i])
            try:
                sig = detect_basis_distortion(dd.symbols[i], "NSE", spot, spot * (1 + float(dd.basis[i])), expiry, when)
            except ValueError:
                continue
            if sig is not None and not math.isnan(sig.score):
                out.append({"symbol": sig.symbol, "score": float(sig.score), "detector": "basis_distortion"})
        return out

    return signals
