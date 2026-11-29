"""
What L3 (and fusion) may see of the L1 peer residuals.

  missing is not zero   a feature with no data stays NaN and is masked downstream (never filled with 0)
  warm-up per feature   a feature counts only after MIN_FEATURE_OBS real observations of its baseline
                        for that instrument (Mahalanobis also requires it per peer group)
  cap                   each z is capped at ±Z_CAP; every cap is logged and returned
"""
from __future__ import annotations

import logging

import numpy as np

from app.nirikshak_ai.normality.cusum import NAMES as CUSUM_NAMES
from app.nirikshak_ai.normality.features import FEATURES

logger = logging.getLogger(__name__)

MIN_FEATURE_OBS = 20
# What L3 sees: the 7 L1 peer residuals, then the 3 CUSUM persistence values.
L3_FEATURES = tuple(FEATURES) + tuple(CUSUM_NAMES)
Z_CAP = 10.0


def prepare(symbols, peer_z: np.ndarray, n_obs: np.ndarray):
    """(masked, capped (N, F) array; caps: [{symbol, feature, z}]). n_obs: baseline observations per cell."""
    z = np.array(peer_z, dtype=float, copy=True)
    z[np.asarray(n_obs) < MIN_FEATURE_OBS] = np.nan
    over = np.abs(z) > Z_CAP
    caps = []
    for i, j in zip(*np.where(over)):
        caps.append({"symbol": symbols[i], "feature": L3_FEATURES[j], "z": round(float(z[i, j]), 2)})
        logger.info("z cap: %s %s z=%.2f capped at ±%g", symbols[i], L3_FEATURES[j], z[i, j], Z_CAP)
    z[over] = np.sign(z[over]) * Z_CAP
    return z, caps
