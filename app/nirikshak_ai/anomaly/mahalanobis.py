"""
Peer-residual robust Mahalanobis distance, NumPy, from scratch.

One exponentially weighted mean and covariance per peer group (−1 = whole
market), updated daily, shrunk towards its diagonal so a few dozen
instruments still give a well-conditioned matrix:

    Σ_shrunk = (1 − λ) Σ + λ diag(Σ)

D² = (x − μ)ᵀ Σ⁻¹ (x − μ); Wilson–Hilferty turns D² (≈ χ² with F degrees of
freedom) into a z-like score without SciPy. Per-feature attribution is
(x − μ)_f · (Σ⁻¹(x − μ))_f, which sums to D². Updates use Huber-style
weights so a single extreme point can't drag the group covariance.
"""
from __future__ import annotations

import numpy as np


def chi2_to_z(d2: np.ndarray, k: int) -> np.ndarray:
    """Wilson–Hilferty: (D²/k)^(1/3) is ≈ normal with mean 1 − 2/(9k), variance 2/(9k)."""
    c = 2.0 / (9.0 * k)
    return (np.cbrt(np.maximum(d2, 0.0) / k) - (1.0 - c)) / np.sqrt(c)


class PeerMahalanobis:
    def __init__(self, n_features: int, alpha: float = 0.05, shrinkage: float = 0.2, min_obs: int = 30,
                 huber_d: float = 4.0):
        self.n_features, self.alpha, self.shrinkage = n_features, alpha, shrinkage
        self.min_obs, self.huber_d = min_obs, huber_d
        self.groups: dict[str, dict] = {}

    def _get(self, g) -> dict:
        key = str(int(g))
        if key not in self.groups:
            F = self.n_features
            self.groups[key] = {"mu": np.zeros(F), "cov": np.eye(F), "n": 0}
        return self.groups[key]

    def _precision(self, st: dict) -> np.ndarray:
        cov = (1 - self.shrinkage) * st["cov"] + self.shrinkage * np.diag(np.diag(st["cov"]))
        return np.linalg.inv(cov + 1e-6 * np.eye(self.n_features))

    def score(self, X: np.ndarray, groups: np.ndarray):
        """(z, attribution (N, F)). NaN z for groups still warming up."""
        X = np.nan_to_num(np.asarray(X, dtype=float), nan=0.0)
        z = np.full(len(X), np.nan)
        attr = np.zeros_like(X)
        for g in np.unique(groups):
            rows = np.where(groups == g)[0]
            st = self._get(g)
            if st["n"] < self.min_obs:
                continue
            P = self._precision(st)
            dev = X[rows] - st["mu"]
            a = dev * (dev @ P)
            attr[rows] = a
            z[rows] = chi2_to_z(a.sum(axis=1), self.n_features)
        return z, attr

    def update(self, X: np.ndarray, groups: np.ndarray, weights=None) -> None:
        X = np.nan_to_num(np.asarray(X, dtype=float), nan=0.0)
        w_all = np.ones(len(X)) if weights is None else np.asarray(weights, dtype=float)
        for g in np.unique(groups):
            rows = np.where(groups == g)[0]
            st = self._get(g)
            Xg, wg = X[rows], w_all[rows]
            if st["n"] >= self.min_obs:                       # Huber: down-weight points far outside the group
                d = np.sqrt(np.maximum(((Xg - st["mu"]) @ self._precision(st) * (Xg - st["mu"])).sum(axis=1), 0))
                wg = wg * np.minimum(1.0, self.huber_d / np.maximum(d, 1e-9))
            if wg.sum() <= 0:
                continue
            m = (wg[:, None] * Xg).sum(axis=0) / wg.sum()
            dev = Xg - m
            c = (wg[:, None] * dev).T @ dev / wg.sum()
            a = self.alpha    # prior μ = 0, Σ = I (inputs are z-scores); a 1-member first day can't zero Σ
            st["mu"] = (1 - a) * st["mu"] + a * m
            st["cov"] = (1 - a) * st["cov"] + a * c
            st["n"] += len(rows)

    def state_dict(self) -> dict:
        return {"n_features": self.n_features, "alpha": self.alpha, "shrinkage": self.shrinkage,
                "min_obs": self.min_obs, "huber_d": self.huber_d,
                "groups": {k: {"mu": v["mu"].tolist(), "cov": v["cov"].tolist(), "n": v["n"]}
                           for k, v in sorted(self.groups.items())}}

    def load_state_dict(self, st: dict) -> None:
        self.n_features, self.alpha, self.shrinkage = st["n_features"], st["alpha"], st["shrinkage"]
        self.min_obs, self.huber_d = st["min_obs"], st["huber_d"]
        self.groups = {k: {"mu": np.array(v["mu"]), "cov": np.array(v["cov"]), "n": v["n"]}
                       for k, v in st["groups"].items()}
