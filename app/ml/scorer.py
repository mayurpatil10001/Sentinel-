"""
Rule-only Anomaly Scorer
========================

Ranks instrument-window pairs by a weighted combination of the individual
detector scores in their FeatureVector.

HONEST STATEMENT OF WHAT THIS IS AND IS NOT
=============================================
This is NOT a manipulation classifier and NOT a machine-learning model.
It is a fixed, hand-weighted combination of rule-detector outputs:

  "Several detectors fired, with these strengths, so rank this window higher."

The output (`composite_score`, in [0, 1]) means "how strongly the rule
detectors fired, weighted by their reliability". It does NOT mean
"this is X% likely to be manipulation".

There is no trained model. `ml_anomaly_score` is always None and
`score_method` is always "rule_only". The previous Isolation Forest (serialized to disk,
trained on detector outputs — audit findings E10/E11) has been removed; it is
replaced by Nirikshak AI (build prompt Phases 3–7).
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from app.ml.features import FeatureVector, SCHEMA_VERSION

logger = logging.getLogger(__name__)

SCORE_METHOD = "rule_only"

# ── Detector weights ──────────────────────────────────────────────────────────
# These weights reflect the relative reliability of each detector type.
# All labels: UNVALIDATED GUESS — needs calibration vs. confirmed cases.
_FALLBACK_WEIGHTS = {
    "circular_trading": 0.30,   # highest confidence — direct counterparty evidence
    "coordinated_pump": 0.20,   # medium — requires volume data
    "oi_concentration": 0.15,   # lower — many innocent explanations
    "oi_decoupling": 0.10,      # lower — requires two consecutive snapshots
    "basis_distortion": 0.15,   # medium — clear mathematical definition
    "option_pinning": 0.10,     # lowest — hardest to distinguish from MM gamma
}
assert abs(sum(_FALLBACK_WEIGHTS.values()) - 1.0) < 1e-9, \
    "Fallback weights must sum to 1.0"


# ── Result types ──────────────────────────────────────────────────────────────

@dataclass
class AnomalyScore:
    """
    The score for one (instrument, window) pair.

    `weighted_baseline_score` — weighted combination of individual detector
    scores.

    `composite_score` — the score to use for ranking; equal to the weighted
    baseline (there is no model to combine it with).

    `ml_anomaly_score` — always None (no ML model). `score_method` — always
    "rule_only".

    `explanation` — human-readable summary of what drove the score.
    """
    instrument_symbol: str
    window_label: str
    scored_at: datetime

    weighted_baseline_score: float
    composite_score: float

    firing_detectors: list[str]              # which detector types fired
    num_detector_types_firing: int
    max_single_detector_score: float

    schema_version: int

    explanation: str = ""
    ml_anomaly_score: Optional[float] = None
    score_method: str = SCORE_METHOD


# ── Scorer ────────────────────────────────────────────────────────────────────

class ManipulationScorer:
    """
    Scores instrument-window feature vectors from rule-detector outputs.

    HARD RULE #3: every AnomalyScore includes an explanation string.
    """

    def score(self, fv: FeatureVector) -> AnomalyScore:
        """
        Compute the rule-only score for a single feature vector.

        HARD RULE #1: raises ValueError if fv is None.
        HARD RULE #3: returned AnomalyScore always includes explanation.

        composite_score is in [0, 1]:
          0.0 = no detector fired
          1.0 = every detector fired at full strength
        """
        if fv is None:
            raise ValueError(
                "ManipulationScorer.score: fv is None. "
                "Pass a FeatureVector from extract_features()."
            )

        if fv.schema_version != SCHEMA_VERSION:
            raise ValueError(
                f"Feature vector schema_version={fv.schema_version} "
                f"does not match current SCHEMA_VERSION={SCHEMA_VERSION}. "
                "Regenerate feature vectors."
            )

        # feats[0]=circular, [4]=pump, [8]=OI_conc, [11]=OI_decouple,
        # [12]=basis, [15]=pinning
        feat = fv.features
        weighted_baseline = (
            _FALLBACK_WEIGHTS["circular_trading"] * feat[0]
            + _FALLBACK_WEIGHTS["coordinated_pump"] * feat[4]
            + _FALLBACK_WEIGHTS["oi_concentration"] * feat[8]
            + _FALLBACK_WEIGHTS["oi_decoupling"] * feat[11]
            + _FALLBACK_WEIGHTS["basis_distortion"] * feat[12]
            + _FALLBACK_WEIGHTS["option_pinning"] * feat[15]
        )
        composite = float(min(1.0, max(0.0, weighted_baseline)))

        firing = []
        if feat[0] > 0: firing.append("circular_trading")
        if feat[4] > 0: firing.append("coordinated_pump")
        if feat[8] > 0: firing.append("oi_concentration")
        if feat[11] > 0: firing.append("oi_decoupling")
        if feat[12] > 0: firing.append("basis_distortion")
        if feat[15] > 0: firing.append("option_pinning")

        max_single = float(max(feat[0], feat[4], feat[8], feat[11], feat[12], feat[15]))

        return AnomalyScore(
            instrument_symbol=fv.instrument_symbol,
            window_label=fv.window_label,
            scored_at=datetime.utcnow(),
            weighted_baseline_score=weighted_baseline,
            composite_score=composite,
            firing_detectors=firing,
            num_detector_types_firing=len(firing),
            max_single_detector_score=max_single,
            schema_version=SCHEMA_VERSION,
            explanation=_build_explanation(fv, firing, weighted_baseline, composite),
        )


def _build_explanation(
    fv: FeatureVector,
    firing: list[str],
    weighted_baseline: float,
    composite: float,
) -> str:
    """Build a human-readable explanation for the AnomalyScore."""
    feat = fv.features

    if not firing:
        return (
            f"{fv.instrument_symbol} [{fv.window_label}]: "
            f"No detector signals. Composite rule score: {composite:.3f}. "
            f"All detectors returned clean. This is a normal observation."
        )

    score_index_map = {
        "circular_trading": (0, "ring score"),
        "coordinated_pump": (4, "pump score"),
        "oi_concentration": (8, "OI concentration score"),
        "oi_decoupling": (11, "OI-IV decoupling score"),
        "basis_distortion": (12, "basis distortion score"),
        "option_pinning": (15, "pinning score"),
    }
    detector_summary = "\n".join(
        f"  • {det}: {score_index_map[det][1]} = {feat[score_index_map[det][0]]:.3f}"
        for det in firing
    )

    co_occurrence_note = (
        f"{len(firing)} independent detector type(s) firing simultaneously "
        f"(co-occurrence increases confidence). "
        if len(firing) > 1
        else "Single detector type firing. "
    )

    caveat = (
        "IMPORTANT: This is a rule-based anomaly score, NOT a manipulation "
        "probability and NOT an ML model output. A high score means several "
        "detectors fired strongly — it does NOT confirm manipulation. "
        "Requires analyst review."
    )

    return (
        f"{fv.instrument_symbol} [{fv.window_label}]: "
        f"Composite rule score: {composite:.3f} "
        f"(weighted baseline: {weighted_baseline:.3f}). "
        f"Firing detectors:\n{detector_summary}\n"
        f"{co_occurrence_note}"
        f"Method: rule_only (no ML model). "
        f"{caveat}"
    )
