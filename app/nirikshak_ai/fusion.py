"""
L5 fusion and ranking (architecture Phase G). Pure NumPy.

case_priority = Σ w_c · x_c / Σ w_c over the components present, every x_c in [0, 1]:
  detector             strongest rule-detector score (0 when none fired)
  anomaly              L3 anomaly score (0 when not scored)
  verdict_head         Nirikshak AI estimate — only once the pattern's model is active (else absent)
  weak_head            weak-label head estimate (absent until it has learned)
  cusum_*              one-sided CUSUM / decision interval h, clipped to [0, 1] (persistence evidence)
Absent heads drop out and the rest are renormalised, so with no heads the fixed formula orders cases
exactly like the earlier interim priority (anomaly + detector). The CUSUM channels start at weight 0: the
learned fusion decides from verdicts whether persistence helps. So do network_proximity and fingerprint_match.

forecast_prior is added on top and never learned: at most FORECAST_CAP of the priority, so a forecast can move a case up
a little but can't make one.

Learned weights (once >= min_verdicts reviewed cases with >= min_per_class of each outcome): after each
verdict, try moving `step` of weight between any two components and keep the single move that most improves
precision@K (K = analyst budget) on the reviewed cases; ties keep the current weights. Weights stay in
[0, 1] and sum to 1. Every change is returned so the service can write a KB event.
shortcut: precision@K is computed over all reviewed cases (last `window`) rather than per review day.
"""
from __future__ import annotations

import numpy as np

from app.nirikshak_ai.normality.cusum import H_DECISION, NAMES as CUSUM_NAMES

INTEL = ("network_proximity", "fingerprint_match")
COMPONENTS = ("detector", "anomaly", "verdict_head", "weak_head") + tuple(CUSUM_NAMES) + INTEL
FORECAST, FORECAST_WEIGHT, FORECAST_CAP = "forecast_prior", 0.1, 0.1
HEADS = ("verdict_head", "weak_head")
FIXED = {"detector": 0.35, "anomaly": 0.35, "verdict_head": 0.2, "weak_head": 0.1,
         **{c: 0.0 for c in (*CUSUM_NAMES, *INTEL)}}


def components(detector=None, anomaly=None, verdict_head=None, weak_head=None, cusum=None, network_proximity=None,
               fingerprint_match=None, forecast_prior=None) -> dict:
    """Raw inputs → component values in [0, 1]; heads stay None when absent."""
    out = {"detector": float(np.clip(detector or 0.0, 0, 1)),
           "anomaly": 0.0 if anomaly is None or anomaly != anomaly else float(np.clip(anomaly, 0, 1)),
           "verdict_head": None if verdict_head is None else float(verdict_head),
           "weak_head": None if weak_head is None else float(weak_head)}
    cusum = cusum or {}
    for c in CUSUM_NAMES:
        v = cusum.get(c)
        out[c] = 0.0 if v is None or v != v else float(np.clip(v / H_DECISION, 0, 1))
    for c, v in zip(INTEL + (FORECAST,), (network_proximity, fingerprint_match, forecast_prior)):
        out[c] = 0.0 if v is None or v != v else float(np.clip(v, 0, 1))
    return out


def priority(comp: dict, weights: dict) -> tuple:
    """(case_priority, breakdown {component: share of the priority it contributed})."""
    present = [c for c in COMPONENTS if comp.get(c) is not None]
    wsum = sum(weights[c] for c in present)
    if wsum <= 0:
        return 0.0, {}
    contrib = {c: weights[c] * comp[c] / wsum for c in present}
    prior = min(FORECAST_WEIGHT * (comp.get(FORECAST) or 0.0), sum(contrib.values()) * FORECAST_CAP / (1 - FORECAST_CAP))
    breakdown = {c: round(v, 4) for c, v in contrib.items() if weights[c] > 0}
    if prior > 0:
        breakdown[FORECAST] = round(prior, 4)
    return float(sum(contrib.values()) + prior), breakdown


def _matrix(records: list) -> tuple:
    X = np.array([[np.nan if r[0][i] is None else r[0][i] for i in range(len(COMPONENTS))] for r in records], dtype=float)
    return X, np.array([r[1] for r in records], dtype=float)


def _scores(X: np.ndarray, w: np.ndarray) -> np.ndarray:
    present = np.isfinite(X)
    wsum = (present * w).sum(axis=1)
    return np.where(wsum > 0, (np.nan_to_num(X) * w).sum(axis=1) / np.where(wsum > 0, wsum, 1), 0.0)


def precision_at_k(X: np.ndarray, y: np.ndarray, w: np.ndarray, k: int) -> float:
    if len(y) == 0:
        return 0.0
    k = min(k, len(y))
    order = np.argsort(-_scores(X, w), kind="stable")[:k]
    return float(y[order].mean())


class FusionLearner:
    def __init__(self, k: int = 20, min_verdicts: int = 30, min_per_class: int = 8, step: float = 0.05,
                 window: int = 2000):
        self.k, self.min_verdicts, self.min_per_class, self.step, self.window = k, min_verdicts, min_per_class, step, window
        self.weights = dict(FIXED)
        self.records: list = []             # [[component values in COMPONENTS order], y]

    def active(self) -> bool:
        ys = [r[1] for r in self.records]
        return len(ys) >= self.min_verdicts and min(sum(ys), len(ys) - sum(ys)) >= self.min_per_class

    def update(self, comp: dict, y: int):
        self.records.append([[comp.get(c) for c in COMPONENTS], int(y)])
        self.records = self.records[-self.window:]
        if not self.active():
            return None
        X, yy = _matrix(self.records)
        w = np.array([self.weights[c] for c in COMPONENTS])
        base = precision_at_k(X, yy, w, self.k)
        best, best_w = base, None
        for i in range(len(COMPONENTS)):
            if w[i] < self.step - 1e-12:
                continue
            for j in range(len(COMPONENTS)):
                if i == j:
                    continue
                cand = w.copy()
                cand[i] -= self.step
                cand[j] += self.step
                cand = np.clip(cand, 0.0, 1.0)
                cand /= cand.sum()
                p = precision_at_k(X, yy, cand, self.k)
                if p > best + 1e-9:
                    best, best_w = p, cand
        if best_w is None:
            return None
        old = dict(self.weights)
        self.weights = {c: round(float(v), 6) for c, v in zip(COMPONENTS, best_w)}
        return {"event_type": "fusion_weights_changed", "old": old, "new": dict(self.weights),
                "precision_at_k_before": base, "precision_at_k_after": best, "k": self.k, "cases": len(yy)}

    def state_dict(self) -> dict:
        return {"k": self.k, "min_verdicts": self.min_verdicts, "min_per_class": self.min_per_class,
                "step": self.step, "window": self.window, "weights": dict(self.weights),
                "records": [[list(r[0]), r[1]] for r in self.records]}

    def load_state_dict(self, d: dict) -> None:
        for k in ("k", "min_verdicts", "min_per_class", "step", "window"):
            setattr(self, k, d[k])
        self.weights = {**dict.fromkeys(COMPONENTS, 0.0), **{c: float(v) for c, v in d["weights"].items()}}
        self.records = [[list(r[0]) + [0.0] * (len(COMPONENTS) - len(r[0])), int(r[1])] for r in d["records"]]
