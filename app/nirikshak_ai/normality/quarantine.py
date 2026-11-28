"""
Quarantine: observations today's model scores as anomalous teach the
baseline less, weight = 1 / (1 + a²). Without it a slow pump gradually
becomes "normal" (tested: it stays anomalous with quarantine, fades without).

The anomaly score a is the larger of
  |z|  today's peer residual, and
  |q|  its persistence: an EW mean of recent peer residuals (factor
       PERSISTENCE_B), standardised so it is N(0, 1) for pure noise.
A slow pump is only moderately unusual on any single day (|z| ≈ 1.5-2.5), so
a weight from |z| alone lets it be learned day by day; its persistence is
large, which is what holds it back.

Weighting biases the learned scale low (ordinary days with |a| ≈ 1-2 count
less than calm ones). For normal noise the weighted mean absolute
deviation settles at SCALE_BIAS of the unweighted one (measured by
simulation, see tests), and the baseline divides it back out so ordinary
noise keeps an honest scale.
"""
from __future__ import annotations

import numpy as np

from app.nirikshak_ai.normality.features import FEATURES

PERSISTENCE_B = 0.2
PERSISTENCE_SD = float(np.sqrt(PERSISTENCE_B / (2.0 - PERSISTENCE_B)))
# (E[w|z|] / E[w]) / E|z| for iid N(0,1) z with this weighting; 400k-step simulation, seed 0
# (tests/test_normality_phase_c.py::test_scale_bias_constant recomputes it).
SCALE_BIAS = 0.7510


class Quarantine:
    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.ewm = np.zeros((0, len(FEATURES)))

    def _grow(self, n: int) -> None:
        if len(self.ewm) < n:
            self.ewm = np.vstack([self.ewm, np.zeros((n - len(self.ewm), len(FEATURES)))])

    def weights(self, idx: np.ndarray, peer_z: np.ndarray) -> np.ndarray:
        """Weights for today's observations; also records today in the persistence average."""
        self._grow(int(idx.max()) + 1 if len(idx) else 0)
        valid = ~np.isnan(peer_z)
        self.ewm[idx] = np.where(valid, (1 - PERSISTENCE_B) * self.ewm[idx] + PERSISTENCE_B * np.nan_to_num(peer_z),
                                 self.ewm[idx])
        if not self.enabled:
            return np.ones_like(peer_z, dtype=float)
        a = np.maximum(np.abs(np.nan_to_num(peer_z)), np.abs(self.ewm[idx] / PERSISTENCE_SD))
        return np.where(valid, 1.0 / (1.0 + a * a), 1.0)   # still warming up → full weight

    def state_dict(self) -> dict:
        return {"enabled": self.enabled, "ewm": self.ewm.tolist()}

    def load_state_dict(self, st: dict) -> None:
        self.enabled = st["enabled"]
        self.ewm = np.array(st["ewm"], dtype=float).reshape(-1, len(FEATURES))
