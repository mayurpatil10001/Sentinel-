"""
Shared pieces of the public-data (T1) detectors.

These detectors work on end-of-day public files, which can show a pattern
consistent with manipulation but never prove it (no order or client data).
Severity is therefore capped at "high"; "critical" needs regulator-tier
evidence. Every threshold comes from app/detection/threshold_registry.py.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from app.detection import threshold_registry as reg

PUBLIC_DATA_NOTE = ("Public end-of-day data (T1): a pattern consistent with manipulation, not proof. "
                    "Thresholds are unvalidated heuristics.")
STANDARD_BANDS = (2.0, 5.0, 10.0, 20.0)   # NSE price-band percentages


@dataclass
class PublicSignal:
    detector: str
    symbol: str
    day: date
    score: float                 # 0..1
    severity: str                # low | medium | high
    explanation: str
    evidence: dict = field(default_factory=dict)


def severity(score: float) -> str:
    return "high" if score >= 0.7 else "medium" if score >= 0.4 else "low"


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, float(x)))


def finite(*vals) -> bool:
    return all(v is not None and not (isinstance(v, float) and math.isnan(v)) for v in vals)


def is_upper_circuit(ret_pct: Optional[float], close: Optional[float], high: Optional[float],
                     band_pct: Optional[float] = None) -> bool:
    """
    Closed at the day's high with a rise at (within tolerance of) the price band.
    Without a known band, the nearest standard NSE band at or below the rise is used.
    """
    if not finite(ret_pct, close, high) or close <= 0 or ret_pct <= 0:
        return False
    tol = reg.get("circuit_band_tolerance_pct")
    if close < high * (1 - 1e-6):
        return False
    bands = (band_pct,) if finite(band_pct) and band_pct else STANDARD_BANDS
    return any(abs(ret_pct - b) <= tol for b in bands)
