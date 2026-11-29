"""
Case-based reasoning over past reviewed cases (build-prompt Phase 3). NumPy only.

Similarity = cosine on standardised features (running mean / std per feature via Welford), computed only
over the features both cases have (NaN masked). Brute force is fine up to ~50k cases; a pattern_type
pre-filter narrows the search. The interface (add / similar / state_dict) stays stable if an index is added.
"""
from __future__ import annotations

import numpy as np


class CaseMemory:
    def __init__(self, n_features: int):
        self.n_features = n_features
        self.n = np.zeros(n_features)
        self.mean = np.zeros(n_features)
        self.m2 = np.zeros(n_features)
        self.X: list = []
        self.meta: list = []      # {alert_id, label, pattern_type}

    def add(self, x, label: str, alert_id: str, pattern_type: str) -> None:
        x = np.asarray(x, dtype=float)
        ok = np.isfinite(x)
        self.n[ok] += 1
        d = np.where(ok, x - self.mean, 0.0)
        self.mean = self.mean + np.where(ok, d / np.maximum(self.n, 1), 0.0)
        self.m2 = self.m2 + np.where(ok, d * (np.nan_to_num(x) - self.mean), 0.0)
        self.X.append(x.tolist())
        self.meta.append({"alert_id": alert_id, "label": label, "pattern_type": pattern_type})

    def _std(self) -> np.ndarray:
        var = np.where(self.n > 1, self.m2 / np.maximum(self.n - 1, 1), 1.0)
        return np.sqrt(np.where(var > 0, var, 1.0))

    def similar(self, x, k: int = 5, pattern_type=None, exclude_alert=None) -> dict:
        if not self.X:
            return {"cases": [], "reason": "no past cases yet"}
        rows = [i for i, m in enumerate(self.meta) if (pattern_type is None or m["pattern_type"] == pattern_type)
                and m["alert_id"] != exclude_alert]
        if not rows:
            return {"cases": [], "reason": f"no past cases for {pattern_type}"}
        A = (np.array([self.X[i] for i in rows]) - self.mean) / self._std()
        q = (np.asarray(x, dtype=float) - self.mean) / self._std()
        both = np.isfinite(A) & np.isfinite(q)
        Az, qz = np.where(both, A, 0.0), np.where(both, q, 0.0)
        num = (Az * qz).sum(axis=1)
        den = np.sqrt((Az ** 2).sum(axis=1)) * np.sqrt((qz ** 2).sum(axis=1))
        sim = np.where(den > 0, num / np.where(den > 0, den, 1.0), 0.0)
        top = np.argsort(-sim, kind="stable")[:k]
        cases = [{**self.meta[rows[j]], "similarity": round(float(sim[j]), 4)} for j in top]
        conf = sum(c["label"] == "confirmed_manipulation" for c in cases)
        return {"cases": cases, "reason": f"{conf} of {len(cases)} nearest past cases were confirmed"}

    def state_dict(self) -> dict:
        return {"n_features": self.n_features, "n": self.n.tolist(), "mean": self.mean.tolist(),
                "m2": self.m2.tolist(), "X": self.X, "meta": self.meta}

    def load_state_dict(self, st: dict) -> None:
        self.n_features = st["n_features"]
        self.n, self.mean, self.m2 = (np.array(st[k], dtype=float) for k in ("n", "mean", "m2"))
        self.X, self.meta = [list(r) for r in st["X"]], [dict(m) for m in st["meta"]]
