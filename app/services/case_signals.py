"""
L2 rule-detector signals the benchmark can compute on an (injected) end-of-day day, so recall is measured
on the case list analysts see, not only on the L3 ranking.

  volume_delivery_divergence  from the day's L1 peer residuals
  basis_distortion            NOT a rule on end-of-day data: the cash close comes from the closing auction while
                              futures trade until 15:40, so the two prices have different timestamps. The basis
                              stays an L1/L3 anomaly feature; basis alerts come from live scans only.
  oi_manipulation             NOT runnable on end-of-day data (it needs an option chain)
"""
from __future__ import annotations

from app.detection.volume_delivery_divergence import detect_volume_delivery_divergence
from app.nirikshak_ai.normality import FEATURES

NOT_RUNNABLE = {"oi_manipulation": "needs an option chain; not available in end-of-day data",
                "basis_distortion": "end-of-day cash and futures prices have different timestamps"}
_J = {f: i for i, f in enumerate(FEATURES)}


def case_signals(dd, l1) -> list[dict]:
    rows = [{"symbol": s, "day": dd.day, "log_volume_pz": l1.peer_z[i, _J["log_volume"]],
             "delivery_pct_pz": l1.peer_z[i, _J["delivery_pct"]], "delivery_pct": dd.delivery_pct[i],
             "delivery_pct_mu": l1.baseline[i, _J["delivery_pct"]], "volume": dd.volume[i]}
            for i, s in enumerate(l1.symbols)]
    return [{"symbol": x.symbol, "score": x.score, "detector": x.detector, "explanation": x.explanation}
            for x in detect_volume_delivery_divergence(rows)]
