"""
Prequential (test-then-train) evaluation (build-prompt Phase 4): the caller records each prediction BEFORE
the learner sees the label. Rolling window (last 200) and all-time: log-loss, Brier, precision at 0.5,
expected calibration error (10 equal-width bins).
"""
from __future__ import annotations

from collections import deque

from app.nirikshak_ai.learners.base import log_loss

N_BINS = 10


def _bin(p: float) -> int:
    return min(int(p * N_BINS), N_BINS - 1)


def _summary(n, ll, br, tp, fp, bins) -> dict:
    if n == 0:
        return {"n": 0, "log_loss": None, "brier": None, "precision_at_0_5": None, "ece": None}
    ece = sum(abs(sp - sy) for c, sp, sy in bins if c) / n
    return {"n": n, "log_loss": ll / n, "brier": br / n,
            "precision_at_0_5": (tp / (tp + fp)) if tp + fp else None, "ece": ece}


class Prequential:
    def __init__(self, window: int = 200):
        self.window = window
        self.recent = deque(maxlen=window)
        self.n, self.ll, self.br, self.tp, self.fp = 0, 0.0, 0.0, 0, 0
        self.bins = [[0, 0.0, 0.0] for _ in range(N_BINS)]   # count, sum p, sum y

    def record(self, p: float, y: int) -> None:
        self.recent.append((float(p), int(y)))
        self.n += 1
        self.ll += log_loss(p, y)
        self.br += (p - y) ** 2
        if p >= 0.5:
            self.tp += y
            self.fp += 1 - y
        b = self.bins[_bin(p)]
        b[0] += 1; b[1] += p; b[2] += y

    def rolling(self) -> dict:
        bins = [[0, 0.0, 0.0] for _ in range(N_BINS)]
        tp = fp = 0
        for p, y in self.recent:
            b = bins[_bin(p)]; b[0] += 1; b[1] += p; b[2] += y
            if p >= 0.5:
                tp += y; fp += 1 - y
        return _summary(len(self.recent), sum(log_loss(p, y) for p, y in self.recent),
                        sum((p - y) ** 2 for p, y in self.recent), tp, fp, bins)

    def all_time(self) -> dict:
        return _summary(self.n, self.ll, self.br, self.tp, self.fp, self.bins)

    def rolling_log_loss(self, last: int) -> float | None:
        xs = list(self.recent)[-last:]
        return sum(log_loss(p, y) for p, y in xs) / len(xs) if xs else None

    def calibration_curve(self) -> list:
        return [{"bin": i, "n": c, "mean_p": sp / c, "frac_pos": sy / c} for i, (c, sp, sy) in enumerate(self.bins) if c]

    def state_dict(self) -> dict:
        return {"window": self.window, "recent": [list(r) for r in self.recent], "n": self.n, "ll": self.ll,
                "br": self.br, "tp": self.tp, "fp": self.fp, "bins": [list(b) for b in self.bins]}

    def load_state_dict(self, d: dict) -> None:
        self.window = d["window"]
        self.recent = deque((tuple(r) for r in d["recent"]), maxlen=self.window)
        self.n, self.ll, self.br, self.tp, self.fp = d["n"], d["ll"], d["br"], d["tp"], d["fp"]
        self.bins = [list(b) for b in d["bins"]]
