"""
Adaptive threshold proposals (build-prompt Phase 6). Pure functions; the service gathers evidence and
writes KB events.

Unit = (threshold_name, segment), segment = liquidity bucket | instrument type.
  precision of alerts above the current threshold ~ Beta(1 + confirmed, 1 + false_positive)
  raise  when the posterior 90 % upper bound < target_precision, with >= min_samples reviewed alerts
  lower  when >= min_near_miss_confirmed reviewed near-misses in the unit were confirmed manipulation
Hard limits: [min, max], at most max_step_pct per change, never with < min_samples reviewed samples,
at most one change per unit per cooldown_days (the service checks the cooldown).
"""
from __future__ import annotations

import math

from app.harm_estimation._stats import betainc


def beta_ppf(q: float, a: float, b: float) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if betainc(a, b, mid) < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def bounded_step(old: float, direction: int, entry: dict) -> float:
    """One step of max_step_pct in `direction` (+1 raise, -1 lower), clamped to [min, max]."""
    new = old * (1 + direction * entry["max_step_pct"] / 100.0)
    return float(min(max(new, entry["min"]), entry["max"]))


def within_limits(old: float, new: float, entry: dict) -> bool:
    if not entry["min"] - 1e-12 <= new <= entry["max"] + 1e-12:
        return False
    return abs(new - old) <= abs(old) * entry["max_step_pct"] / 100.0 + 1e-9


def propose(old: float, entry: dict, confirmed: int, false_pos: int, nm_confirmed: int, nm_reviewed: int,
            cfg: dict) -> dict | None:
    """A proposal dict or None. reviewed alerts = confirmed + false_pos (inconclusive not counted)."""
    reviewed = confirmed + false_pos
    a, b = 1 + confirmed, 1 + false_pos
    upper = beta_ppf(0.9, a, b)
    evidence = {"reviewed_alerts": reviewed, "confirmed": confirmed, "false_positive": false_pos,
                "near_miss_reviewed": nm_reviewed, "near_miss_confirmed": nm_confirmed,
                "posterior": {"a": a, "b": b, "precision_upper_90": round(upper, 4), "mean": round(a / (a + b), 4)}}
    if reviewed + nm_reviewed < cfg["min_samples"]:
        return None
    stricter = +1 if entry.get("sense", ">=") == ">=" else -1     # "<=" thresholds get stricter by shrinking
    if nm_confirmed >= cfg["min_near_miss_confirmed"]:
        direction, effect, why = -stricter, "looser", (
            f"{nm_confirmed} reviewed near-misses just short of the threshold were confirmed manipulation: "
            "the threshold looks too strict")
    elif reviewed >= cfg["min_samples"] and upper < cfg["target_precision"]:
        direction, effect, why = stricter, "stricter", (
            f"precision of alerts past the threshold is low (90 % upper bound {upper:.2f} < "
            f"target {cfg['target_precision']}, {reviewed} reviewed)")
    else:
        return None
    new = bounded_step(old, direction, entry)
    if math.isclose(new, old):
        return None                                  # already at the limit
    return {"old": old, "new": new, "direction": "raise" if direction > 0 else "lower", "effect": effect,
            "reason": why, **evidence}
