"""Online Platt scaling: p_cal = sigmoid(a * logit(p) + b), SGD on the weighted log-loss; starts as identity."""
from __future__ import annotations

from app.nirikshak_ai.learners.base import logit, sigmoid


class OnlinePlatt:
    def __init__(self, eta: float = 0.02):
        self.a, self.b, self.eta = 1.0, 0.0, eta

    def transform(self, p: float) -> float:
        return sigmoid(self.a * logit(p) + self.b)

    def update(self, p: float, y: int, w: float = 1.0) -> None:
        s = logit(p)
        g = (self.transform(p) - y) * w
        self.a -= self.eta * g * s
        self.b -= self.eta * g

    def state_dict(self) -> dict:
        return {"a": self.a, "b": self.b, "eta": self.eta}

    def load_state_dict(self, d: dict) -> None:
        self.a, self.b, self.eta = d["a"], d["b"], d["eta"]
