"""
Circuit-hit streaks (architecture L2 #4): repeated upper circuits in an
illiquid scrip while its peers are not hitting circuits.

Input: the instrument's recent daily rows (dicts: day, ret_pct, close, high,
band_pct optional) oldest first, its median daily turnover (₹ crore), and
the peer group's upper-circuit rate over the same window.
"""
from __future__ import annotations

from app.detection import near_miss
from app.detection import threshold_registry as reg
from app.detection.public_common import PUBLIC_DATA_NOTE, PublicSignal, clamp01, is_upper_circuit, severity

NAME = "circuit_streak"


def upper_circuit_days(history: list[dict]) -> list:
    return [r["day"] for r in history
            if is_upper_circuit(r.get("ret_pct"), r.get("close"), r.get("high"), r.get("band_pct"))]


def detect_circuit_streak(symbol: str, history: list[dict], median_turnover_cr: float,
                          peer_upper_circuit_rate: float, segment: str = None):
    window, min_hits = reg.get("circuit_streak_window"), reg.get("circuit_streak_min_hits", segment)
    if not history or median_turnover_cr >= reg.get("pump_illiquid_turnover_cr"):
        return None
    recent = history[-window:]
    hits = upper_circuit_days(recent)
    if len(hits) < min_hits or peer_upper_circuit_rate > reg.get("circuit_peer_max_rate"):
        if len(hits) < min_hits and peer_upper_circuit_rate <= reg.get("circuit_peer_max_rate"):
            near_miss.record(NAME, "circuit_streak_min_hits", len(hits), min_hits, recent[-1]["day"],
                             {"upper_circuit_days": [d.isoformat() for d in hits]}, symbol=symbol, segment=segment)
        return None
    days, last = [r["day"] for r in recent], hits[-1]
    if len(days) - 1 - days.index(last) > reg.get("circuit_max_age_days"):
        return None                                  # the streak is over
    score = clamp01(0.4 + 0.1 * (len(hits) - min_hits) + 0.3 * (1 - peer_upper_circuit_rate /
                                                               max(reg.get("circuit_peer_max_rate"), 1e-9)))
    expl = (f"{symbol}: {len(hits)} upper circuits in the last {len(recent)} trading days "
            f"({', '.join(d.isoformat() for d in hits)}) in an illiquid scrip (median turnover "
            f"₹{median_turnover_cr:.2f} cr/day), while its peers hit upper circuits on "
            f"{peer_upper_circuit_rate:.0%} of days. {PUBLIC_DATA_NOTE}")
    return PublicSignal(NAME, symbol, last, score, severity(score), expl,
                        {"upper_circuit_days": [d.isoformat() for d in hits], "window": len(recent),
                         "median_turnover_cr": median_turnover_cr, "peer_rate": peer_upper_circuit_rate})
