"""
One-sided CUSUM per instrument over L1 peer residuals — persistence evidence.

    S_t = max(0, S_{t−1} + s·z_t − k)        k = 0.5 (slack, in σ units), decision level h = 5

Channels (direction s): volume up (log-volume residual, +), delivery % falling (delivery residual, −),
return up (return residual, +). After a channel fires (S ≥ h) it resets to 0 as soon as the residual is
back to normal (s·z < k). A missing residual (NaN) leaves the state as it is and gives a missing value
that day. n = number of real residuals seen (the L3 warm-up counts it like any feature).
State is JSON, so KB snapshots carry it and replays stay deterministic.
"""
from __future__ import annotations

import numpy as np

from app.nirikshak_ai.normality.features import FEATURES

CHANNELS = (("cusum_volume_up", "log_volume", 1.0), ("cusum_delivery_down", "delivery_pct", -1.0),
            ("cusum_return_up", "log_return", 1.0))
NAMES = tuple(c[0] for c in CHANNELS)
K_SLACK, H_DECISION = 0.5, 5.0


class Cusum:
    def __init__(self, k: float = K_SLACK, h: float = H_DECISION):
        self.k, self.h = k, h
        self.symbols: list[str] = []
        self._index: dict[str, int] = {}
        C = len(CHANNELS)
        self.s = np.zeros((0, C))
        self.fired = np.zeros((0, C), dtype=bool)
        self.n = np.zeros((0, C), dtype=np.int64)

    def _ensure(self, symbols) -> np.ndarray:
        new = [s for s in symbols if s not in self._index]
        if new:
            for s in new:
                self._index[s] = len(self.symbols)
                self.symbols.append(s)
            C = len(CHANNELS)
            self.s = np.vstack([self.s, np.zeros((len(new), C))])
            self.fired = np.vstack([self.fired, np.zeros((len(new), C), dtype=bool)])
            self.n = np.vstack([self.n, np.zeros((len(new), C), dtype=np.int64)])
        return np.array([self._index[s] for s in symbols], dtype=np.int64)

    def update(self, symbols, peer_z: np.ndarray):
        """(values (N, 3) after today, NaN where today's residual is missing; n (N, 3) before today)."""
        idx = self._ensure(symbols)
        n_before = self.n[idx].copy()
        out = np.full((len(symbols), len(CHANNELS)), np.nan)
        for c, (_, feat, sign) in enumerate(CHANNELS):
            z = sign * peer_z[:, FEATURES.index(feat)]
            ok = np.isfinite(z)
            s, fired = self.s[idx, c], self.fired[idx, c]
            back_to_normal = ok & fired & (np.nan_to_num(z) < self.k)
            new = np.where(ok, np.maximum(0.0, s + np.nan_to_num(z) - self.k), s)
            new = np.where(back_to_normal, 0.0, new)
            fired = np.where(back_to_normal, False, fired | (new >= self.h))
            self.s[idx, c], self.fired[idx, c] = new, fired
            self.n[idx, c] += ok
            out[:, c] = np.where(ok, new, np.nan)
        return out, n_before

    def state_dict(self) -> dict:
        return {"k": self.k, "h": self.h, "symbols": self.symbols, "s": self.s.tolist(),
                "fired": self.fired.astype(int).tolist(), "n": self.n.tolist()}

    def load_state_dict(self, st: dict) -> None:
        self.k, self.h = st["k"], st["h"]
        self.symbols = list(st["symbols"])
        self._index = {s: i for i, s in enumerate(self.symbols)}
        C = len(CHANNELS)
        self.s = np.array(st["s"], dtype=float).reshape(-1, C)
        self.fired = np.array(st["fired"], dtype=bool).reshape(-1, C)
        self.n = np.array(st["n"], dtype=np.int64).reshape(-1, C)
