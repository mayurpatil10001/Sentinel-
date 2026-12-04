"""
Feature library (architecture Phase H): a PREDEFINED catalogue of candidate features built from an
instrument's recent L1 peer residuals. Snapshots always store every catalogue feature (frozen at detection
time, from days strictly before the alert); the engine feeds a catalogue feature to the learners only
while it is active, and activates / retires features ONLY from this catalogue, at most
max_changes_per_week times a week, by their mutual information with verdicts. Every change is a KB event;
the active set is part of the replayed state, so rollback restores it.
"""
from __future__ import annotations

import math

import numpy as np

from app.nirikshak_ai.normality.features import FEATURES as L1_FEATURES

WINDOW = 5
CATALOGUE_V2 = tuple(
    [f"lib_{f}_pz_mean5" for f in L1_FEATURES] + [f"lib_{f}_pz_maxabs5" for f in L1_FEATURES]
    + [f"lib_{f}_pz_lag1" for f in L1_FEATURES]
    + ["lib_volume_minus_delivery_pz", "lib_return_x_volume_pz"]
)
# Each stock's network proximity, SEBI-case resemblance and 30-day risk, as known the day before the alert.
INTELLIGENCE = ("lib_network_proximity", "lib_fingerprint_match", "lib_forecast_risk_30d")
CATALOGUE = CATALOGUE_V2 + INTELLIGENCE


def compute(history: list) -> dict:
    """history: per-day dicts {f'{feature}_pz': value}, oldest → newest, all strictly before the alert day.
    Missing → NaN (never 0)."""
    out = dict.fromkeys(CATALOGUE, float("nan"))
    if not history:
        return out
    last = history[-WINDOW:]
    for f in L1_FEATURES:
        vals = [r.get(f"{f}_pz") for r in last]
        vals = [float(v) for v in vals if v is not None and v == v]
        if vals:
            out[f"lib_{f}_pz_mean5"] = float(np.mean(vals))
            out[f"lib_{f}_pz_maxabs5"] = float(np.max(np.abs(vals)))
        if len(history) >= 2:
            v = history[-2].get(f"{f}_pz")
            if v is not None and v == v:
                out[f"lib_{f}_pz_lag1"] = float(v)
    t = history[-1]
    g = lambda k: t.get(k) if t.get(k) is not None and t.get(k) == t.get(k) else None
    if g("log_volume_pz") is not None and g("delivery_pct_pz") is not None:
        out["lib_volume_minus_delivery_pz"] = float(g("log_volume_pz") - g("delivery_pct_pz"))
    if g("log_return_pz") is not None and g("log_volume_pz") is not None:
        out["lib_return_x_volume_pz"] = float(np.clip(g("log_return_pz") * g("log_volume_pz"), -100, 100))
    return out


def mutual_information(values, labels, bins: int = 4) -> float:
    """MI (bits) between a feature (quantile-binned, present values only) and binary labels."""
    v = np.asarray(values, dtype=float)
    y = np.asarray(labels, dtype=int)
    ok = np.isfinite(v)
    v, y = v[ok], y[ok]
    if len(v) < 2 or len(set(y)) < 2:
        return 0.0
    edges = np.unique(np.quantile(v, np.linspace(0, 1, bins + 1)[1:-1]))
    b = np.searchsorted(edges, v, side="right")
    mi = 0.0
    for bi in np.unique(b):
        pb = np.mean(b == bi)
        for yi in (0, 1):
            pj = np.mean((b == bi) & (y == yi))
            if pj > 0:
                mi += pj * math.log2(pj / (pb * np.mean(y == yi)))
    return float(mi)


class FeatureSelector:
    def __init__(self, cfg: dict):
        self.activate_mi = float(cfg.get("activate_mi", 0.05))
        self.retire_mi = float(cfg.get("retire_mi", 0.02))
        self.min_cases = int(cfg.get("min_cases", 30))
        self.max_changes = int(cfg.get("max_changes_per_week", 2))
        self.active: list = []                # catalogue names, in activation order
        self.changes: dict = {}               # ISO week → number of changes

    def step(self, week: str, names: tuple, X: list, labels: list) -> list:
        """Consider activating / retiring catalogue features given reviewed cases (raw feature rows and labels
        1/0). Returns change events (at most the week's remaining budget)."""
        budget = self.max_changes - self.changes.get(week, 0)
        if budget <= 0 or len(labels) < self.min_cases:
            return []
        A = np.array(X, dtype=float)
        ix = {n: i for i, n in enumerate(names)}
        scored = []
        for f in CATALOGUE:                    # never anything outside the catalogue
            col = A[:, ix[f]]
            if np.isfinite(col).sum() < self.min_cases:
                continue
            scored.append((mutual_information(col, labels), f))
        events = []
        for mi, f in sorted(scored, key=lambda t: (-t[0], t[1])):
            if len(events) >= budget:
                break
            if f not in self.active and mi >= self.activate_mi:
                self.active.append(f)
                events.append({"event_type": "feature_activated", "feature": f, "mutual_information": round(mi, 5)})
        for mi, f in sorted(scored, key=lambda t: (t[0], t[1])):
            if len(events) >= budget:
                break
            if f in self.active and mi < self.retire_mi:
                self.active.remove(f)
                events.append({"event_type": "feature_retired", "feature": f, "mutual_information": round(mi, 5)})
        if events:
            self.changes[week] = self.changes.get(week, 0) + len(events)
            for e in events:
                e.update(week=week, active=list(self.active), cases=len(labels))
        return events

    def state_dict(self) -> dict:
        return {"activate_mi": self.activate_mi, "retire_mi": self.retire_mi, "min_cases": self.min_cases,
                "max_changes": self.max_changes, "active": list(self.active), "changes": dict(self.changes)}

    def load_state_dict(self, d: dict) -> None:
        for k in ("activate_mi", "retire_mi", "min_cases", "max_changes"):
            setattr(self, k, d[k])
        self.active, self.changes = list(d["active"]), dict(d["changes"])
