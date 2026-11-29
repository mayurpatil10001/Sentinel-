"""
Drift detectors from scratch (build-prompt Phase 5). Page-Hinkley on the prequential log-loss stream, ADWIN
on the positive-label rate. Detection only: drift never changes a threshold by itself.
"""
from __future__ import annotations

import math


class PageHinkley:
    """Detects an increase in the mean of a stream (log-loss getting worse)."""

    def __init__(self, delta: float = 0.05, lam: float = 10.0, min_instances: int = 30):
        self.delta, self.lam, self.min_instances = delta, lam, min_instances
        self.reset()

    def reset(self) -> None:
        self.n, self.mean, self.cum, self.min_cum = 0, 0.0, 0.0, 0.0

    def update(self, x: float) -> bool:
        self.n += 1
        self.mean += (x - self.mean) / self.n
        self.cum += x - self.mean - self.delta
        self.min_cum = min(self.min_cum, self.cum)
        if self.n >= self.min_instances and self.cum - self.min_cum > self.lam:
            self.reset()
            return True
        return False

    def state_dict(self) -> dict:
        return dict(vars(self))

    def load_state_dict(self, d: dict) -> None:
        for k, v in d.items():
            setattr(self, k, v)


class Adwin:
    """
    ADWIN (Bifet & Gavalda), exact version over a capped window: drop the oldest part while some split
    has |mean_old - mean_new| >= eps_cut = sqrt(ln(4n/delta) / (2m)), m = harmonic mean of the two sizes.
    shortcut: O(window) per update with max_window=500, fine for verdict streams; use buckets if it grows.
    """

    def __init__(self, delta: float = 0.002, max_window: int = 500, min_split: int = 10):
        self.delta, self.max_window, self.min_split = delta, max_window, min_split
        self.window: list = []

    def update(self, x: float) -> bool:
        self.window.append(float(x))
        if len(self.window) > self.max_window:
            self.window.pop(0)
        changed = False
        while True:
            n = len(self.window)
            if n < 2 * self.min_split:
                return changed
            total, head, cut = sum(self.window), 0.0, None
            for i in range(self.min_split, n - self.min_split + 1):
                head = sum(self.window[:i]) if i == self.min_split else head + self.window[i - 1]
                n0, n1 = i, n - i
                m = 1.0 / (1.0 / n0 + 1.0 / n1)
                eps = math.sqrt(math.log(4.0 * n / self.delta) / (2.0 * m))
                if abs(head / n0 - (total - head) / n1) >= eps:
                    cut = i
                    break
            if cut is None:
                return changed
            self.window = self.window[cut:]
            changed = True

    def mean(self) -> float | None:
        return sum(self.window) / len(self.window) if self.window else None

    def state_dict(self) -> dict:
        return {"delta": self.delta, "max_window": self.max_window, "min_split": self.min_split,
                "window": list(self.window)}

    def load_state_dict(self, d: dict) -> None:
        self.delta, self.max_window, self.min_split = d["delta"], d["max_window"], d["min_split"]
        self.window = list(d["window"])
