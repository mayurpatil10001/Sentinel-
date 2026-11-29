"""Hedge (multiplicative weights) over learners: w_i *= exp(-eta * sample_weight * logloss_i), normalised."""
from __future__ import annotations

import math

from app.nirikshak_ai.learners.base import OnlineLearner, log_loss


class HedgeEnsemble(OnlineLearner):
    def __init__(self, learners: dict, eta: float = 0.5):
        self.learners, self.eta = learners, eta
        self.weights = {k: 1.0 / len(learners) for k in learners}

    def member_probas(self, x) -> dict:
        return {k: m.predict_proba(x) for k, m in self.learners.items()}

    def predict_proba(self, x) -> float:
        p = self.member_probas(x)
        return float(sum(self.weights[k] * p[k] for k in p))

    def update(self, x, y: int, w: float = 1.0) -> None:
        p = self.member_probas(x)
        new = {k: self.weights[k] * math.exp(-self.eta * w * log_loss(p[k], y)) for k in p}
        tot = sum(new.values())
        self.weights = {k: v / tot for k, v in new.items()} if tot > 0 else {k: 1.0 / len(p) for k in p}
        for m in self.learners.values():
            m.update(x, y, w)

    def state_dict(self) -> dict:
        return {"eta": self.eta, "weights": dict(self.weights),
                "learners": {k: m.state_dict() for k, m in self.learners.items()}}

    def load_state_dict(self, d: dict) -> None:
        self.eta, self.weights = d["eta"], {k: float(v) for k, v in d["weights"].items()}
        for k, m in self.learners.items():
            m.load_state_dict(d["learners"][k])
