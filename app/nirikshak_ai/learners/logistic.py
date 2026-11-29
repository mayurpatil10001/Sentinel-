"""
Online logistic regression from scratch (build-prompt Phase 4).

AdaGrad per-coordinate rates, L2, intercept. NaN-masked inputs: a missing feature contributes 0 and gets no
gradient (nor L2 decay). Class imbalance: the sample weight is multiplied by 1 / running class frequency,
capped at 10. lr_scale lets the engine raise the rate temporarily after drift.

optimizer="sgd" is plain constant-rate SGD in sklearn's update order (w <- (1 - eta*alpha) w - eta*g*x), used
only to check agreement with SGDClassifier(loss="log_loss") in tests; production uses AdaGrad.
"""
from __future__ import annotations

import numpy as np

from app.nirikshak_ai.learners.base import OnlineLearner, sigmoid


class OnlineLogistic(OnlineLearner):
    def __init__(self, n_features: int, eta: float = 0.1, l2: float = 1e-3, optimizer: str = "adagrad",
                 balance: bool = True, max_class_weight: float = 10.0):
        self.n_features, self.eta, self.l2, self.optimizer = n_features, eta, l2, optimizer
        self.balance, self.max_class_weight = balance, max_class_weight
        self.w = np.zeros(n_features)
        self.b = 0.0
        self.G = np.zeros(n_features)
        self.Gb = 0.0
        self.counts = [0.0, 0.0]
        self.lr_scale = 1.0

    def _z(self, x):
        x = np.asarray(x, dtype=float)
        ok = np.isfinite(x)
        return float(np.dot(self.w[ok], x[ok]) + self.b), x, ok

    def predict_proba(self, x) -> float:
        return sigmoid(self._z(x)[0])

    def contributions(self, x) -> np.ndarray:
        """w_i * x_i per feature (0 where missing)."""
        x = np.asarray(x, dtype=float)
        return np.where(np.isfinite(x), self.w * np.nan_to_num(x), 0.0)

    def class_weight(self, y: int) -> float:
        if not self.balance:
            return 1.0
        freq = (self.counts[y] + 1.0) / (sum(self.counts) + 2.0)
        return min(1.0 / freq, self.max_class_weight)

    def update(self, x, y: int, w: float = 1.0) -> None:
        z, x, ok = self._z(x)
        sw = w * self.class_weight(y)
        self.counts[y] += w
        g = (sigmoid(z) - y) * sw
        eta = self.eta * self.lr_scale
        if self.optimizer == "sgd":
            self.w[ok] = (1.0 - eta * self.l2) * self.w[ok] - eta * g * x[ok]
            self.b -= eta * g
            return
        gw = g * x[ok] + self.l2 * self.w[ok]
        self.G[ok] += gw * gw
        self.w[ok] -= eta * gw / (np.sqrt(self.G[ok]) + 1e-8)
        self.Gb += g * g
        self.b -= eta * g / (np.sqrt(self.Gb) + 1e-8)

    def state_dict(self) -> dict:
        return {"n_features": self.n_features, "eta": self.eta, "l2": self.l2, "optimizer": self.optimizer,
                "balance": self.balance, "max_class_weight": self.max_class_weight, "w": self.w.tolist(),
                "b": self.b, "G": self.G.tolist(), "Gb": self.Gb, "counts": list(self.counts),
                "lr_scale": self.lr_scale}

    def load_state_dict(self, d: dict) -> None:
        for k in ("n_features", "eta", "l2", "optimizer", "balance", "max_class_weight", "b", "Gb", "lr_scale"):
            setattr(self, k, d[k])
        self.w, self.G = np.array(d["w"], dtype=float), np.array(d["G"], dtype=float)
        self.counts = [float(c) for c in d["counts"]]
