"""Input of one trading day and the L1 features derived from it."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

import numpy as np

# Order matters: it is the column order of every (N, F) array in this package.
FEATURES = ("log_return", "log_volume", "delivery_pct", "log_turnover", "range", "oi_change", "basis")

# Smallest scale per feature, so a quiet history can't make tiny moves look huge.
SCALE_FLOOR = {"log_return": 0.005, "log_volume": 0.05, "delivery_pct": 1.0, "log_turnover": 0.05,
               "range": 0.002, "oi_change": 0.01, "basis": 0.001}

# Shown next to the feature: the end-of-day cash close is set in an auction while futures trade until 15:40.
LABELS = {"basis": "basis (different timestamps)"}


@dataclass
class DayData:
    """
    One day, one row per instrument. Arrays align with `symbols`; NaN = not available.
      close, high, low, volume, turnover   from the CM bhavcopy
      delivery_pct                         from the delivery file (0..100)
      oi_change, basis                     near-month future: ΔOI / OI and (future − spot) / spot
    """
    day: date
    symbols: list
    close: np.ndarray
    high: np.ndarray
    low: np.ndarray
    volume: np.ndarray
    turnover: np.ndarray
    delivery_pct: np.ndarray = None
    oi_change: np.ndarray = None
    basis: np.ndarray = None
    sector: Optional[list] = None
    extra: dict = field(default_factory=dict)

    def __post_init__(self):
        n = len(self.symbols)
        for name in ("close", "high", "low", "volume", "turnover", "delivery_pct", "oi_change", "basis"):
            v = getattr(self, name)
            setattr(self, name, np.full(n, np.nan) if v is None else np.asarray(v, dtype=float))


def _log_pos(x: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(x > 0, np.log(np.where(x > 0, x, 1.0)), np.nan)


def derive(dd: DayData, prev_close: np.ndarray) -> np.ndarray:
    """(N, F) feature matrix. prev_close aligns with dd.symbols (NaN for a first appearance)."""
    with np.errstate(divide="ignore", invalid="ignore"):
        ok = (dd.close > 0) & (prev_close > 0)
        log_ret = np.where(ok, np.log(np.where(ok, dd.close, 1.0) / np.where(ok, prev_close, 1.0)), np.nan)
        rng = np.where(dd.close > 0, (dd.high - dd.low) / dd.close, np.nan)
    cols = {"log_return": log_ret, "log_volume": _log_pos(dd.volume), "delivery_pct": dd.delivery_pct,
            "log_turnover": _log_pos(dd.turnover), "range": rng, "oi_change": dd.oi_change, "basis": dd.basis}
    return np.column_stack([cols[f] for f in FEATURES]).astype(float)
