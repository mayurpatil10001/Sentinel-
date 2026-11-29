"""
Peer-residual robust Mahalanobis distance, NumPy, from scratch — with missing data MASKED.

One exponentially weighted mean and covariance per peer group (−1 = whole
market), updated daily, shrunk towards its diagonal:

    Σ_shrunk = (1 − λ) Σ + λ diag(Σ)

Missing is not zero: a NaN feature is left out — of the update (moments are
learned pairwise, only from rows where both features exist) and of the
score (D² uses only the features that row has AND that the model has seen at
least MIN_FEATURE_OBS times). A row is scored with its peer group's model once
that model has warmed up on every feature, else with the market-wide model
(−1), which every row updates. Wilson–Hilferty turns D² (≈ χ² with k = number
of features used) into a z-like score without SciPy. Per-feature attribution
is (x − μ)_f · (Σ⁻¹(x − μ))_f over the features used; it sums to D².
"""
from __future__ import annotations

import numpy as np

from app.nirikshak_ai.anomaly.inputs import MIN_FEATURE_OBS


def chi2_to_z(d2: np.ndarray, k) -> np.ndarray:
    """Wilson–Hilferty: (D²/k)^(1/3) is ≈ normal with mean 1 − 2/(9k), variance 2/(9k)."""
    k = np.asarray(k, dtype=float)
    c = 2.0 / (9.0 * k)
    return (np.cbrt(np.maximum(d2, 0.0) / k) - (1.0 - c)) / np.sqrt(c)


class PeerMahalanobis:
    def __init__(self, n_features: int, alpha: float = 0.05, shrinkage: float = 0.2, min_obs: int = MIN_FEATURE_OBS,
                 huber_d: float = 4.0):
        self.n_features, self.alpha, self.shrinkage = n_features, alpha, shrinkage
        self.min_obs, self.huber_d = min_obs, huber_d
        self.groups: dict[str, dict] = {}

    def _get(self, g) -> dict:
        key = str(int(g))
        if key not in self.groups:
            F = self.n_features
            # prior μ = 0, Σ = I: inputs are z-scores
            self.groups[key] = {"mu": np.zeros(F), "cov": np.eye(F), "n": np.zeros(F, dtype=np.int64)}
        return self.groups[key]

    def _shrunk(self, st: dict) -> np.ndarray:
        return (1 - self.shrinkage) * st["cov"] + self.shrinkage * np.diag(np.diag(st["cov"]))

    def _d2(self, st: dict, X: np.ndarray, use: np.ndarray):
        """Per-row D², attribution and k, using only the `use` (N, F) features of each row."""
        d2 = np.full(len(X), np.nan)
        attr = np.zeros_like(X)
        k = np.zeros(len(X), dtype=np.int64)
        cov = self._shrunk(st)
        patterns, inv = np.unique(use, axis=0, return_inverse=True)
        for pi, pat in enumerate(patterns):
            rows = np.where(inv.ravel() == pi)[0]
            idx = np.where(pat)[0]
            if len(idx) == 0:
                continue
            P = np.linalg.inv(cov[np.ix_(idx, idx)] + 1e-6 * np.eye(len(idx)))
            dev = X[np.ix_(rows, idx)] - st["mu"][idx]
            a = dev * (dev @ P)
            attr[np.ix_(rows, idx)] = a
            d2[rows] = a.sum(axis=1)
            k[rows] = len(idx)
        return d2, attr, k

    def _model_for(self, g) -> int:
        """The peer group's own model once it has seen every feature the market model knows MIN times;
        until then the market-wide model (−1). A re-clustering then never brings a cold model into scoring."""
        market = self._get(-1)
        if int(g) == -1:
            return -1
        st = self._get(g)
        known = market["n"] >= self.min_obs
        return int(g) if known.any() and bool(np.all(st["n"][known] >= self.min_obs)) else -1

    def score(self, X: np.ndarray, groups: np.ndarray, with_k: bool = False):
        """(z, attribution (N, F)[, k = features used per row]). NaN z where a row has no usable feature."""
        X = np.asarray(X, dtype=float)
        z = np.full(len(X), np.nan)
        attr = np.zeros_like(X)
        k_used = np.zeros(len(X), dtype=np.int64)
        models = np.array([self._model_for(g) for g in groups], dtype=np.int64) if len(groups) else groups
        for g in np.unique(models):
            rows = np.where(models == g)[0]
            st = self._get(g)
            use = np.isfinite(X[rows]) & (st["n"] >= self.min_obs)
            d2, a, k = self._d2(st, np.nan_to_num(X[rows]), use)   # NaNs are excluded by `use`, never used as 0
            ok = k > 0
            z[rows[ok]] = chi2_to_z(d2[ok], k[ok])
            attr[rows] = a
            k_used[rows] = k
        return (z, attr, k_used) if with_k else (z, attr)

    def update(self, X: np.ndarray, groups: np.ndarray, weights=None) -> None:
        X = np.asarray(X, dtype=float)
        w_all = np.ones(len(X)) if weights is None else np.asarray(weights, dtype=float)
        groups = np.asarray(groups, dtype=np.int64)
        # every row also teaches the market-wide model (−1), the fallback for groups still warming up
        batches = [(-1, np.arange(len(X)))] + [(int(g), np.where(groups == g)[0]) for g in np.unique(groups) if g != -1]
        for g, rows in batches:
            st = self._get(g)
            Xg, wg = X[rows], w_all[rows].copy()
            M = np.isfinite(Xg)
            use = M & (st["n"] >= self.min_obs)
            if use.any():                                   # Huber: down-weight points far outside the group
                d2, _, _ = self._d2(st, np.nan_to_num(Xg), use)
                d = np.sqrt(np.nan_to_num(np.maximum(d2, 0), nan=0.0))
                wg = wg * np.minimum(1.0, self.huber_d / np.maximum(d, 1e-9))
            W = M * wg[:, None]                             # weight per cell; 0 where missing
            cnt = W.sum(axis=0)
            if cnt.sum() <= 0:
                continue
            Xz = np.where(M, Xg, 0.0)                        # only multiplied by W (0 where missing)
            m = np.where(cnt > 0, (W * Xz).sum(axis=0) / np.where(cnt > 0, cnt, 1), st["mu"])
            dev = np.where(M, Xg - m, 0.0) * np.sqrt(np.maximum(wg, 0))[:, None]
            pw = (np.sqrt(W).T @ np.sqrt(W))                  # pairwise weight totals
            c = np.where(pw > 0, (dev.T @ dev) / np.where(pw > 0, pw, 1), st["cov"])
            a = self.alpha
            seen = cnt > 0
            st["mu"] = np.where(seen, (1 - a) * st["mu"] + a * m, st["mu"])
            both = pw > 0
            st["cov"] = np.where(both, (1 - a) * st["cov"] + a * c, st["cov"])
            st["n"] = st["n"] + M.sum(axis=0)

    def state_dict(self) -> dict:
        return {"n_features": self.n_features, "alpha": self.alpha, "shrinkage": self.shrinkage,
                "min_obs": self.min_obs, "huber_d": self.huber_d,
                "groups": {k: {"mu": v["mu"].tolist(), "cov": v["cov"].tolist(), "n": v["n"].tolist()}
                           for k, v in sorted(self.groups.items())}}

    def load_state_dict(self, st: dict) -> None:
        self.n_features, self.alpha, self.shrinkage = st["n_features"], st["alpha"], st["shrinkage"]
        self.min_obs, self.huber_d = st["min_obs"], st["huber_d"]
        self.groups = {k: {"mu": np.array(v["mu"]), "cov": np.array(v["cov"]),
                           "n": np.array(v["n"], dtype=np.int64)} for k, v in st["groups"].items()}
