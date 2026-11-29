"""
L3 anomaly engine: one call per day on the L1 peer residuals.

    result = engine.step(day, symbols, peer_z (N, F), peer_group (N,))

Inputs: L1 peer residuals already prepared by anomaly.inputs.prepare (warm-up masked, capped at ±10).
Missing features are NaN and stay masked — never 0.

Scores BEFORE learning (as L1 does). anomaly_score = mean of the available
model z-scores: Half-Space Trees (anomaly standardised by its own running
mean / std) and peer Mahalanobis (Wilson–Hilferty z). Attribution: share of
each feature in the Mahalanobis D² (sums to 1 per row), the HST
leave-one-feature-out drop where Mahalanobis is still warming up.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import numpy as np

from app.nirikshak_ai.anomaly.half_space_trees import HalfSpaceTrees
from app.nirikshak_ai.anomaly.mahalanobis import PeerMahalanobis
from app.nirikshak_ai.normality.features import FEATURES

STATE_VERSION = 3   # 3: coverage-weighted percentile fusion (2: masked inputs, HST on CM features only)
# HST needs every input feature; F&O features (OI change, basis) exist for few instruments → Mahalanobis only.
CORE_FEATURES = ("log_return", "log_volume", "delivery_pct", "log_turnover", "range")
CORE_IDX = [FEATURES.index(f) for f in CORE_FEATURES]
FUSIONS = ("coverage_percentile", "mean_z")


def _percentile(v: np.ndarray) -> np.ndarray:
    """Rank of each finite value among today's finite values, as (rank − 0.5) / n ∈ (0, 1); NaN stays NaN."""
    out = np.full(len(v), np.nan)
    ok = np.isfinite(v)
    n = int(ok.sum())
    if n:
        order = np.argsort(np.argsort(v[ok], kind="stable"), kind="stable")
        out[ok] = (order + 0.5) / n
    return out
HST_MIN_POINTS = 100
HST_MIN_SD = 0.01


@dataclass
class AnomalyResult:
    day: date
    symbols: list
    hst: np.ndarray            # HST anomaly in [0, 1]
    hst_z: np.ndarray
    maha_z: np.ndarray
    anomaly_score: np.ndarray  # ranking score: coverage-weighted daily percentile (0..1); NaN = not scored
    attribution: np.ndarray    # (N, F), rows sum to 1 where scored
    anomaly_z: np.ndarray = None  # coverage-weighted z (case threshold, quarantine, case volume)


class AnomalyEngine:
    def __init__(self, seed: int = 7, quarantine_z: float = 3.0, fusion: str = "coverage_percentile"):
        if fusion not in FUSIONS:
            raise ValueError(f"fusion must be one of {FUSIONS}")
        self.fusion = fusion
        F = len(FEATURES)
        self.hst = HalfSpaceTrees(len(CORE_FEATURES), seed=seed)
        self.maha = PeerMahalanobis(F)
        self.quarantine_z = quarantine_z
        self.hst_mean, self.hst_m2, self.hst_n = 0.0, 0.0, 0
        self.last_day: Optional[date] = None

    def step(self, day: date, symbols: list, peer_z: np.ndarray, groups: np.ndarray) -> AnomalyResult:
        if self.last_day is not None and day <= self.last_day:
            raise ValueError(f"Days must be fed in order: got {day} after {self.last_day}.")
        h, hz, mz, score, attr, X, groups, ready, zc = self._score(peer_z, groups)
        self._learn(X, groups, h, zc, ready)
        self.last_day = day
        return AnomalyResult(day, list(symbols), h, hz, mz, score, attr, zc)

    def score_only(self, peer_z: np.ndarray, groups: np.ndarray) -> np.ndarray:
        """Coverage-weighted anomaly z with the current state, learning nothing (evaluation of stored days)."""
        return self._score(peer_z, groups)[8]

    def _score(self, peer_z, groups):
        # Missing is not zero: NaN features stay NaN. HST runs on the CM features only and scores only rows
        # that have all of them; Mahalanobis masks per row. Nothing is filled with 0.
        X = np.asarray(peer_z, dtype=float)
        groups = np.asarray(groups, dtype=np.int64)
        ready = np.isfinite(X).any(axis=1)          # nothing usable yet → not scored, not learned
        Xc = X[:, CORE_IDX]
        hst_ok = np.isfinite(Xc).all(axis=1)
        h = np.full(len(X), np.nan)
        if hst_ok.any():
            h[hst_ok] = self.hst.anomaly(Xc[hst_ok])
        # No HST z until its anomaly spread is known (else z explodes, quarantine blocks all learning
        # and the spread never grows); floor the spread for the same reason.
        sd = max(np.sqrt(self.hst_m2 / max(self.hst_n - 1, 1)), HST_MIN_SD)
        hz = (h - self.hst_mean) / sd if self.hst_n >= HST_MIN_POINTS else np.full(len(X), np.nan)
        mz, mattr, k_maha = self.maha.score(X, groups, with_k=True)
        # Coverage weights: the share of the row's observed features each model can see
        # (HST: the 5 CM features when it scores the row; Mahalanobis: the features it used).
        observed = np.isfinite(X).sum(axis=1).astype(float)
        w_h = np.where(np.isfinite(hz), len(CORE_IDX) / np.maximum(observed, 1), 0.0)
        w_m = np.where(np.isfinite(mz), k_maha / np.maximum(observed, 1), 0.0)
        wsum = w_h + w_m
        with np.errstate(all="ignore"):
            zc = np.where((wsum > 0) & ready, (w_h * np.nan_to_num(hz) + w_m * np.nan_to_num(mz)) / wsum, np.nan)
            if self.fusion == "mean_z":                     # legacy: plain mean of the model z's
                stacked = np.vstack([hz, mz])
                n_ok = np.sum(~np.isnan(stacked), axis=0)
                score = np.where((n_ok > 0) & ready, np.nansum(stacked, axis=0) / np.maximum(n_ok, 1), np.nan)
                zc = score
            else:                                           # daily percentile per model, coverage-weighted
                ph, pm = _percentile(hz), _percentile(mz)
                score = np.where((wsum > 0) & ready,
                                 (w_h * np.nan_to_num(ph) + w_m * np.nan_to_num(pm)) / np.where(wsum > 0, wsum, 1), np.nan)
        attr = np.abs(mattr)
        need = (attr.sum(axis=1) <= 0) & hst_ok
        if need.any() and self.hst.windows:
            a = np.zeros((int(need.sum()), X.shape[1]))
            a[:, CORE_IDX] = np.maximum(self.hst.attribution(Xc[need]), 0.0)
            attr[need] = a
        tot = attr.sum(axis=1, keepdims=True)
        attr = np.where(tot > 0, attr / np.where(tot > 0, tot, 1.0), 0.0)
        return h, hz, mz, score, attr, X, groups, ready, zc

    def _learn(self, X, groups, h, score, ready) -> None:
        """score = coverage-weighted anomaly z (quarantine threshold in z units)."""
        # quarantine: clear anomalies don't shape "normal"
        w = np.where((np.nan_to_num(score, nan=0.0) > self.quarantine_z) | ~ready, 0.0, 1.0)
        core_ok = np.isfinite(X[:, CORE_IDX]).all(axis=1) & (w > 0)
        self.hst.update(X[core_ok][:, CORE_IDX])
        if (w > 0).any():
            self.maha.update(X[w > 0], groups[w > 0])
        hv = h[~np.isnan(h) & (w > 0)]
        if len(hv):                                            # running mean / M2 (batch-combined) of normal points
            nb, mb = len(hv), float(hv.mean())
            m2b = float(((hv - mb) ** 2).sum())
            n = self.hst_n + nb
            d = mb - self.hst_mean
            self.hst_mean += d * nb / n
            self.hst_m2 += m2b + d * d * self.hst_n * nb / n
            self.hst_n = n

    def state_dict(self) -> dict:
        return {"version": STATE_VERSION, "features": list(FEATURES), "quarantine_z": self.quarantine_z,
                "fusion": self.fusion,
                "hst": self.hst.state_dict(), "maha": self.maha.state_dict(),
                "hst_stats": [self.hst_mean, self.hst_m2, self.hst_n],
                "last_day": self.last_day.isoformat() if self.last_day else None}

    def load_state_dict(self, st: dict) -> None:
        if st.get("version") != STATE_VERSION or st.get("features") != list(FEATURES):
            raise ValueError("Anomaly state was written by a different version / feature set.")
        self.quarantine_z = st["quarantine_z"]
        self.fusion = st["fusion"]
        self.hst.load_state_dict(st["hst"])
        self.maha.load_state_dict(st["maha"])
        self.hst_mean, self.hst_m2, self.hst_n = st["hst_stats"]
        self.last_day = date.fromisoformat(st["last_day"]) if st["last_day"] else None
