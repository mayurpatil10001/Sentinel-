"""
Robust per-instrument baselines: an exponentially weighted location and MAD
per feature, with Huber clipping (an extreme day moves the baseline by at
most `huber_c` scales). Observation weights come from the quarantine.
"""
from __future__ import annotations

import warnings

import numpy as np

from app.nirikshak_ai.normality.features import FEATURES, SCALE_FLOOR

# The baseline tracks the MEAN absolute deviation: σ = √(π/2) × E|x − μ| for normal data.
MEAN_ABS_TO_SIGMA = float(np.sqrt(np.pi / 2.0))
CROSS_SECTION_FLOOR = 0.10


class RobustBaselines:
    def __init__(self, alpha: float = 0.05, min_obs: int = 10, huber_c: float = 3.0, scale_bias: float = 1.0):
        self.alpha, self.min_obs, self.huber_c = alpha, min_obs, huber_c
        self.scale_bias = scale_bias   # < 1 when updates are quarantine-weighted (see quarantine.SCALE_BIAS)
        self.symbols: list[str] = []
        self._index: dict[str, int] = {}
        F = len(FEATURES)
        self.mu = np.zeros((0, F))
        self.mad = np.zeros((0, F))
        self.n = np.zeros((0, F), dtype=np.int64)
        self.floor = np.array([SCALE_FLOOR[f] for f in FEATURES])

    def ensure(self, symbols) -> np.ndarray:
        new = [s for s in symbols if s not in self._index]
        if new:
            for s in new:
                self._index[s] = len(self.symbols)
                self.symbols.append(s)
            pad = np.zeros((len(new), len(FEATURES)))
            self.mu = np.vstack([self.mu, pad])
            self.mad = np.vstack([self.mad, pad])
            self.n = np.vstack([self.n, pad.astype(np.int64)])
        return np.array([self._index[s] for s in symbols], dtype=np.int64)

    def scale(self, idx: np.ndarray) -> np.ndarray:
        # The EW MAD starts at 0, so early on it underestimates (after 10 updates at α=0.05 it is
        # only 40 % of the way there) and every z looks 2.5× too big. Divide by 1-(1-α)^(n-1),
        # the bias correction of an EW average started at zero.
        updates = np.maximum(self.n[idx] - 1, 1)
        correction = 1.0 - np.power(1.0 - self.alpha, updates)
        return np.maximum(MEAN_ABS_TO_SIGMA * self.mad[idx] / correction / self.scale_bias, self.floor)

    def score(self, idx: np.ndarray, X: np.ndarray):
        """(z, mu, scale) for today's values, using the baseline BEFORE today is learned.

        Scale floor from the cross-section: at least CROSS_SECTION_FLOOR × the median scale of that
        feature across today's warmed-up instruments, so a near-constant history can't make huge z."""
        mu, s = self.mu[idx].copy(), self.scale(idx)
        warm = self.n[idx] >= self.min_obs
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)          # a feature nobody has yet → no floor
            cs = np.nanmedian(np.where(warm, s, np.nan), axis=0)
        s = np.maximum(s, np.nan_to_num(CROSS_SECTION_FLOOR * cs, nan=0.0))
        z = (X - mu) / s
        z[(self.n[idx] < self.min_obs) | np.isnan(X)] = np.nan
        return z, mu, s

    def update(self, idx: np.ndarray, X: np.ndarray, weights: np.ndarray) -> None:
        valid = ~np.isnan(X)
        first = valid & (self.n[idx] == 0)
        later = valid & ~first
        mu, mad, s = self.mu[idx], self.mad[idx], self.scale(idx)
        xc = np.clip(np.nan_to_num(X), mu - self.huber_c * s, mu + self.huber_c * s)
        a = self.alpha * np.nan_to_num(weights, nan=1.0)
        new_mu = np.where(later, mu + a * (xc - mu), np.where(first, np.nan_to_num(X), mu))
        new_mad = np.where(later, mad + a * (np.abs(xc - mu) - mad), mad)
        self.mu[idx], self.mad[idx] = new_mu, new_mad
        self.n[idx] += valid

    def state_dict(self) -> dict:
        return {"alpha": self.alpha, "min_obs": self.min_obs, "huber_c": self.huber_c,
                "scale_bias": self.scale_bias, "symbols": self.symbols,
                "mu": self.mu.tolist(), "mad": self.mad.tolist(), "n": self.n.tolist()}

    def load_state_dict(self, st: dict) -> None:
        self.alpha, self.min_obs, self.huber_c = st["alpha"], st["min_obs"], st["huber_c"]
        self.scale_bias = st["scale_bias"]
        self.symbols = list(st["symbols"])
        self._index = {s: i for i, s in enumerate(self.symbols)}
        F = len(FEATURES)
        self.mu = np.array(st["mu"], dtype=float).reshape(-1, F)
        self.mad = np.array(st["mad"], dtype=float).reshape(-1, F)
        self.n = np.array(st["n"], dtype=np.int64).reshape(-1, F)
