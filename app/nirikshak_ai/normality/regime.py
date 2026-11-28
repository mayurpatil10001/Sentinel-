"""
Market regime per day (calm / volatile / trending / event) with an online
k-means (from scratch) on four market-wide features:
  breadth     share of instruments that rose
  index_ret   median log return
  dispersion  cross-sectional MAD of log returns (a VIX-like proxy from EOD data)
  turnover    log of total turnover
Features are standardised with running means/variances. Cluster names come
from the centroids: the most dispersed is "volatile", the largest |index_ret|
of the rest "trending", the highest turnover of the rest "event", the rest "calm".
"""
from __future__ import annotations

import numpy as np

NAMES = ("calm", "volatile", "trending", "event")
WARMING_UP = "warming up"


def market_features(log_returns: np.ndarray, turnover: np.ndarray) -> np.ndarray:
    r = log_returns[~np.isnan(log_returns)]
    t = turnover[~np.isnan(turnover)]
    if len(r) == 0:
        return np.full(4, np.nan)
    med = float(np.median(r))
    return np.array([float(np.mean(r > 0)), med, float(np.median(np.abs(r - med))),
                     float(np.log(t.sum())) if t.sum() > 0 else np.nan])


class RegimeModel:
    def __init__(self, k: int = 4, warmup: int = 20, min_rate: float = 0.02):
        self.k, self.warmup, self.min_rate = k, warmup, min_rate
        self.n = 0
        self.mean = np.zeros(4)
        self.m2 = np.zeros(4)
        self.centroids: list = []
        self.counts: list = []

    def _std(self, x: np.ndarray) -> np.ndarray:
        var = self.m2 / max(self.n - 1, 1)
        return (x - self.mean) / np.sqrt(np.where(var > 0, var, 1.0))

    def names(self) -> list[str]:
        """Name per centroid, derived from where the centroid sits."""
        if len(self.centroids) < self.k:
            return [WARMING_UP] * len(self.centroids)
        C = np.array(self.centroids)
        left = list(range(len(C)))
        out = [""] * len(C)
        for name, score in (("volatile", C[:, 2]), ("trending", np.abs(C[:, 1])), ("event", C[:, 3])):
            j = max(left, key=lambda i: score[i])
            out[j] = name
            left.remove(j)
        for j in left:
            out[j] = "calm"
        return out

    def label(self, feats: np.ndarray) -> str:
        if self.n < self.warmup or len(self.centroids) < self.k or np.any(np.isnan(feats)):
            return WARMING_UP
        x = self._std(feats)
        j = int(np.argmin([np.sum((x - np.array(c)) ** 2) for c in self.centroids]))
        return self.names()[j]

    def update(self, feats: np.ndarray) -> None:
        if np.any(np.isnan(feats)):
            return
        self.n += 1                                        # Welford running mean / variance
        d = feats - self.mean
        self.mean = self.mean + d / self.n
        self.m2 = self.m2 + d * (feats - self.mean)
        if self.n < self.warmup:
            return
        x = self._std(feats)
        if len(self.centroids) < self.k:
            self.centroids.append(x.tolist())
            self.counts.append(1)
            return
        j = int(np.argmin([np.sum((x - np.array(c)) ** 2) for c in self.centroids]))
        self.counts[j] += 1
        rate = max(1.0 / self.counts[j], self.min_rate)
        self.centroids[j] = (np.array(self.centroids[j]) + rate * (x - np.array(self.centroids[j]))).tolist()

    def state_dict(self) -> dict:
        return {"k": self.k, "warmup": self.warmup, "min_rate": self.min_rate, "n": self.n,
                "mean": self.mean.tolist(), "m2": self.m2.tolist(), "centroids": self.centroids,
                "counts": self.counts}

    def load_state_dict(self, st: dict) -> None:
        self.k, self.warmup, self.min_rate, self.n = st["k"], st["warmup"], st["min_rate"], st["n"]
        self.mean, self.m2 = np.array(st["mean"]), np.array(st["m2"])
        self.centroids, self.counts = [list(c) for c in st["centroids"]], list(st["counts"])
