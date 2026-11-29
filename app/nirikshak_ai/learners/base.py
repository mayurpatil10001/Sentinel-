"""OnlineLearner interface (build-prompt Phase 4). NumPy only; state is JSON-serialisable (no pickle)."""
from __future__ import annotations

import math

import numpy as np

P_EPS = 1e-6


def clip_p(p: float) -> float:
    return min(max(float(p), P_EPS), 1.0 - P_EPS)


def sigmoid(z: float) -> float:
    z = min(max(float(z), -35.0), 35.0)
    return 1.0 / (1.0 + math.exp(-z))


def logit(p: float) -> float:
    p = clip_p(p)
    return math.log(p / (1.0 - p))


def log_loss(p: float, y: int) -> float:
    p = clip_p(p)
    return -math.log(p) if y == 1 else -math.log(1.0 - p)


class OnlineLearner:
    def predict_proba(self, x: np.ndarray) -> float:
        raise NotImplementedError

    def update(self, x: np.ndarray, y: int, w: float = 1.0) -> None:
        raise NotImplementedError

    def state_dict(self) -> dict:
        raise NotImplementedError

    def load_state_dict(self, d: dict) -> None:
        raise NotImplementedError
