"""
Online Gaussian Naive Bayes from scratch (build-prompt Phase 4): weighted Welford mean/variance per class and
feature, a variance floor, Laplace-smoothed priors. Missing features (NaN) are skipped in update and predict.
"""
from __future__ import annotations

import math

import numpy as np

from app.nirikshak_ai.learners.base import OnlineLearner, sigmoid


class OnlineGaussianNB(OnlineLearner):
    def __init__(self, n_features: int, var_floor: float = 1e-3):
        self.n_features, self.var_floor = n_features, var_floor
        self.W = np.zeros((2, n_features))
        self.mean = np.zeros((2, n_features))
        self.m2 = np.zeros((2, n_features))
        self.prior_w = [0.0, 0.0]

    def predict_proba(self, x) -> float:
        x = np.asarray(x, dtype=float)
        ok = np.isfinite(x) & (self.W[0] > 0) & (self.W[1] > 0)
        tot = sum(self.prior_w)
        z = math.log((self.prior_w[1] + 1.0) / (tot + 2.0)) - math.log((self.prior_w[0] + 1.0) / (tot + 2.0))
        if ok.any():
            var = np.maximum(self.m2[:, ok] / np.maximum(self.W[:, ok], 1e-12), self.var_floor)
            ll = -0.5 * (np.log(2 * np.pi * var) + (x[ok] - self.mean[:, ok]) ** 2 / var)
            z += float(ll[1].sum() - ll[0].sum())
        return sigmoid(z)

    def update(self, x, y: int, w: float = 1.0) -> None:
        x = np.asarray(x, dtype=float)
        ok = np.isfinite(x)
        self.prior_w[y] += w
        self.W[y, ok] += w
        d = x[ok] - self.mean[y, ok]
        self.mean[y, ok] += w * d / self.W[y, ok]
        self.m2[y, ok] += w * d * (x[ok] - self.mean[y, ok])

    def state_dict(self) -> dict:
        return {"n_features": self.n_features, "var_floor": self.var_floor, "W": self.W.tolist(),
                "mean": self.mean.tolist(), "m2": self.m2.tolist(), "prior_w": list(self.prior_w)}

    def load_state_dict(self, d: dict) -> None:
        self.n_features, self.var_floor = d["n_features"], d["var_floor"]
        self.W, self.mean, self.m2 = (np.array(d[k], dtype=float) for k in ("W", "mean", "m2"))
        self.prior_w = [float(v) for v in d["prior_w"]]
