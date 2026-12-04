"""
Forecast of which stocks may become a target (NIRIKSHAK_JKL_SPEC Phase L). Every feature is 0–1 and NaN when unknown.
Until enough confirmed cases exist there is only the rule-based index; the model uses the same online learners as L4.
"""
from __future__ import annotations

import numpy as np

from app.nirikshak_ai.learners.base import logit, sigmoid
from app.nirikshak_ai.models import Bundle

DISCLAIMER = "Forecast of elevated risk based on public data. Not evidence of manipulation."
HORIZONS = (30, 90)
NEEDED = 30                                  # positive resolved labels before a model is trained
NEGATIVES = 40                               # unaffected stocks kept per forecast day when training
FEATURES = {
    "low_turnover": "low turnover", "promoter_holding": "high promoter holding", "promoter_fell": "promoter holding fell",
    "low_delivery": "low delivery %", "no_trade_days": "days without trades", "on_list": "on the ASM/GSM list",
    "left_list": "left the ASM/GSM list recently", "band_cut": "price band cut recently", "past_alerts": "earlier alerts",
    "past_confirmed": "confirmed before", "network": "close to linked traders", "linked_entities": "linked to high-scoring clusters",
    "fingerprint": "resembles a past case", "peer_return": "rising faster than its peers", "volatile_market": "volatile market",
}


def rule_index(x: np.ndarray, weights: dict) -> tuple[np.ndarray, np.ndarray]:
    """(index 0–1 per stock, each feature's share of it). Unknown features are left out, not counted as zero risk."""
    w = np.array([float(weights.get(f, 0.0)) for f in FEATURES])
    known = np.isfinite(x) * w
    total = known.sum(axis=1, keepdims=True)
    share = np.nan_to_num(x) * known / np.where(total > 0, total, 1.0)
    return share.sum(axis=1), share


def drivers(share: np.ndarray) -> list[str]:
    names = list(FEATURES.values())
    return [", ".join(names[j] for j in np.argsort(-row, kind="stable")[:3] if row[j] > 0) for row in share]


def train(days: list[tuple[int, np.ndarray, np.ndarray, np.ndarray]]) -> dict:
    """
    days: (seed, features, y, weight) per past forecast day, oldest first. Nearly every stock is unaffected, so only a
    sample of those is learned from; `kept` puts the probabilities back on the real scale.
    """
    bundle, kept, seen = Bundle(len(FEATURES)), 0, 0
    for seed, x, y, w in days:
        neg = np.flatnonzero(y == 0)
        rng = np.random.default_rng(seed)
        some = rng.choice(neg, min(NEGATIVES, len(neg)), replace=False)
        kept, seen = kept + len(some), seen + len(neg)
        for i in rng.permutation(np.concatenate([np.flatnonzero(y == 1), some])):
            bundle.update(x[i], int(y[i]), float(w[i]))
    return {"bundle": bundle.state_dict(), "kept": kept / max(seen, 1)}


def predict(state: dict, x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(probability per stock, what pushed it up per feature)"""
    bundle = Bundle(len(FEATURES))
    bundle.load_state_dict(state["bundle"])
    shift = np.log(max(state["kept"], 1e-9))
    return (np.array([sigmoid(logit(bundle.predict(row)) + shift) for row in x]),
            np.array([bundle.logistic.contributions(row) for row in x]).reshape(x.shape))


def scores(p: np.ndarray, y: np.ndarray, bins: int = 10) -> dict:
    """Brier score, calibration error and the calibration curve; bins hold equally many forecasts because most are tiny."""
    curve = [{"n": len(i), "mean_p": float(p[i].mean()), "frac_pos": float(y[i].mean())} for i in np.array_split(np.argsort(p, kind="stable"), bins) if len(i)]
    return {"brier": float(np.mean((p - y) ** 2)), "ece": sum(b["n"] * abs(b["mean_p"] - b["frac_pos"]) for b in curve) / len(p), "curve": curve}
