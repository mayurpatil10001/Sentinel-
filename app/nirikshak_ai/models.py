"""
Model sets for verdict learning (build-prompt Phase 4, items 6-7).

One bundle (Hedge over logistic + Gaussian NB, then online Platt, with its own prequential metrics) per
pattern_type, plus a global bundle trained on every verdict. Cold start: a pattern is "active" only with
>= min_verdicts effective trainable verdicts and >= min_per_class of each class (config/nirikshak_ai.yaml);
until then predict() returns status "insufficient_evidence". When active, the probability blends pattern and
global by verdict count: lambda = n_pattern / (n_pattern + min_verdicts).
"""
from __future__ import annotations

from app.nirikshak_ai.learners import HedgeEnsemble, OnlineGaussianNB, OnlineLogistic, OnlinePlatt
from app.nirikshak_ai.metrics import Prequential

GLOBAL = "__global__"



def readiness_text(verdicts: int, confirmed: int, false_positive: int, need: int, per_class: int) -> str:
    """A pattern's AI needs `need` verdicts and `per_class` of each outcome; this shows all three counts."""
    return f"{verdicts}/{need} verdicts · {confirmed}/{per_class} confirmed · {false_positive}/{per_class} false positive"

class Bundle:
    def __init__(self, n_features: int):
        self.ens = HedgeEnsemble({"logistic": OnlineLogistic(n_features), "naive_bayes": OnlineGaussianNB(n_features)})
        self.platt = OnlinePlatt()
        self.metrics = Prequential()
        self.counts = [0, 0]

    @property
    def logistic(self) -> OnlineLogistic:
        return self.ens.learners["logistic"]

    def predict(self, x) -> float:
        return self.platt.transform(self.ens.predict_proba(x))

    def update(self, x, y: int, w: float) -> float:
        """Test-then-train: record the prediction, then learn. Returns the pre-update probability."""
        raw = self.ens.predict_proba(x)
        p = self.platt.transform(raw)
        self.metrics.record(p, y)
        self.ens.update(x, y, w)
        self.platt.update(raw, y, w)
        self.counts[y] += 1
        return p

    def state_dict(self) -> dict:
        return {"ens": self.ens.state_dict(), "platt": self.platt.state_dict(),
                "metrics": self.metrics.state_dict(), "counts": list(self.counts)}

    def load_state_dict(self, d: dict) -> None:
        self.ens.load_state_dict(d["ens"]); self.platt.load_state_dict(d["platt"])
        self.metrics.load_state_dict(d["metrics"]); self.counts = [int(c) for c in d["counts"]]


class PatternModels:
    def __init__(self, n_features: int, min_verdicts: int = 30, min_per_class: int = 8):
        self.n_features, self.min_verdicts, self.min_per_class = n_features, min_verdicts, min_per_class
        self.bundles: dict = {GLOBAL: Bundle(n_features)}

    def _bundle(self, pattern: str) -> Bundle:
        if pattern not in self.bundles:
            self.bundles[pattern] = Bundle(self.n_features)
        return self.bundles[pattern]

    def is_active(self, pattern: str) -> bool:
        c = self.bundles[pattern].counts if pattern in self.bundles else [0, 0]
        return sum(c) >= self.min_verdicts and min(c) >= self.min_per_class

    def readiness(self, pattern: str) -> str:
        """Both cold-start rules: "34/30 verdicts · 0/8 confirmed · 34/8 false positive"."""
        fp, conf = self.bundles[pattern].counts if pattern in self.bundles else [0, 0]
        return readiness_text(fp + conf, conf, fp, self.min_verdicts, self.min_per_class)

    def n_verdicts(self, pattern: str) -> int:
        return sum(self.bundles[pattern].counts) if pattern in self.bundles else 0

    def predict(self, x, pattern: str) -> dict:
        n = self.n_verdicts(pattern)
        if not self.is_active(pattern):
            return {"status": "insufficient_evidence", "probability": None, "trained_on_n": n,
                    "needed": self.min_verdicts, "readiness": self.readiness(pattern)}
        lam = n / (n + self.min_verdicts)
        p = lam * self.bundles[pattern].predict(x) + (1 - lam) * self.bundles[GLOBAL].predict(x)
        return {"status": "active", "probability": float(p), "trained_on_n": n, "blend_pattern_weight": lam}

    def update(self, x, y: int, w: float, pattern: str) -> dict:
        """Prequential update of the pattern and global bundles; returns the pre-update probabilities."""
        return {"pattern": self._bundle(pattern).update(x, y, w), "global": self.bundles[GLOBAL].update(x, y, w)}

    def set_lr_scale(self, pattern: str, scale: float) -> None:
        self._bundle(pattern).logistic.lr_scale = scale

    def state_dict(self) -> dict:
        return {"n_features": self.n_features, "min_verdicts": self.min_verdicts,
                "min_per_class": self.min_per_class, "bundles": {k: b.state_dict() for k, b in self.bundles.items()}}

    def load_state_dict(self, d: dict) -> None:
        self.n_features, self.min_verdicts, self.min_per_class = d["n_features"], d["min_verdicts"], d["min_per_class"]
        self.bundles = {}
        for k, st in d["bundles"].items():
            self._bundle(k).load_state_dict(st)
