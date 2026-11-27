"""
app/ml/ohlcv_scorer.py
========================
Per-session grouping of OHLCV detector outputs — rule only, no ML model.

There is no trained model. OHLCVScorer.score() always returns
(None, "rule_only"): alerts carry ml_anomaly_score=None, and the UI shows "—"
for that column. The previous serialized Isolation Forest (trained on detector
outputs — audit findings E10/E11) has been removed; it is replaced by
Nirikshak AI (build prompt Phases 3–7).

FEATURE VECTOR (schema_version=1)
---------------------------------
  vol_spike_score, price_anomaly_score, thin_vol_score, momentum_score,
  sustained_vol_score — the max score of each OHLCV detector for the session
  (0 if it did not fire).
"""

from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Optional, Tuple

SCHEMA_VERSION: int = 1
SCORE_METHOD = "rule_only"


@dataclass
class OHLCVFeatureVector:
    """Detector outputs for one (symbol, session-date) pair."""
    symbol: str
    event_date: date
    vol_spike_score: float = 0.0
    price_anomaly_score: float = 0.0
    thin_vol_score: float = 0.0
    momentum_score: float = 0.0
    sustained_vol_score: float = 0.0

    @property
    def n_firing(self) -> int:
        """How many distinct detector types fired (score > 0)."""
        return sum(1 for s in [
            self.vol_spike_score, self.price_anomaly_score,
            self.thin_vol_score, self.momentum_score, self.sustained_vol_score,
        ] if s > 0)

    @property
    def max_score(self) -> float:
        return max(
            self.vol_spike_score, self.price_anomaly_score,
            self.thin_vol_score, self.momentum_score, self.sustained_vol_score,
        )


def build_feature_vector(
    symbol: str,
    event_date: date,
    detections: List[Dict],
) -> OHLCVFeatureVector:
    """
    Build an OHLCVFeatureVector from the list of detection dicts returned
    by detection_worker.run_detection_for_symbol() for a single session.
    """
    fv = OHLCVFeatureVector(symbol=symbol, event_date=event_date)
    for d in detections:
        pt = d.get("pattern_type", "")
        sc = float(d.get("score", 0.0))
        if pt == "volume_spike":
            fv.vol_spike_score = max(fv.vol_spike_score, sc)
        elif pt == "price_anomaly":
            fv.price_anomaly_score = max(fv.price_anomaly_score, sc)
        elif pt == "thin_volume_pump":
            fv.thin_vol_score = max(fv.thin_vol_score, sc)
        elif pt == "momentum_reversal":
            fv.momentum_score = max(fv.momentum_score, sc)
        elif pt == "sustained_volume":
            fv.sustained_vol_score = max(fv.sustained_vol_score, sc)
    return fv


class OHLCVScorer:
    """Rule-only scorer: there is no ML model, so there is no ML score."""

    def score(self, fv: OHLCVFeatureVector) -> Tuple[Optional[float], str]:
        """Return (ml_anomaly_score, score_method) — always (None, "rule_only")."""
        return None, SCORE_METHOD


_scorer_instance: Optional[OHLCVScorer] = None


def get_scorer() -> OHLCVScorer:
    """Return the module-level scorer."""
    global _scorer_instance
    if _scorer_instance is None:
        _scorer_instance = OHLCVScorer()
    return _scorer_instance
