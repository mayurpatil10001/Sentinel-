"""
Quarantine: observations today's model already scores as anomalous teach the
baseline less, weight = 1 / (1 + z²). Without it a slow pump gradually
becomes "normal" and the system goes blind to it (tested).
"""
import numpy as np


def weights(anomaly_z: np.ndarray, enabled: bool = True) -> np.ndarray:
    if not enabled:
        return np.ones_like(anomaly_z, dtype=float)
    w = 1.0 / (1.0 + np.square(anomaly_z))
    return np.where(np.isnan(anomaly_z), 1.0, w)   # still warming up → full weight
