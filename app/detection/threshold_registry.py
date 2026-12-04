"""
app/detection/threshold_registry.py
=====================================
Single registry of every numeric threshold used in Sentinel detectors.

Each entry has:
  name        — identifier used in code and API
  value       — the actual number passed to the detector
  basis       — "UNVALIDATED_HEURISTIC" or "VALIDATED_CITATION"
  citation    — real order number + date + URL, or "none"
  validated   — True only when citation is a real, verifiable SEBI order
  notes       — honest explanation of where the number came from

HARD RULE: If citation == "none", basis MUST be "UNVALIDATED_HEURISTIC".
           No threshold may be labelled "SEBI CASE" without a matching entry
           here that has validated=True and a real citation URL.

Reviewer note (2026-11-10): Every threshold in the original detection_worker.py
was labelled "SEBI CASE" with comments like "cited in multiple adjudication orders".
No order number, date, or URL was provided. After searching SEBI's orders archive
at https://www.sebi.gov.in/enforcement/orders/all-orders.html, we could not find
the specific quantitative thresholds cited (e.g., "z>2.5σ" or "volume 3×") in any
published order. All thresholds are therefore re-labelled UNVALIDATED_HEURISTIC.

If a future analyst locates a verifiable SEBI order that cites a specific quantitative
threshold, they should:
  1. Add the order number, date, and URL to the citation field.
  2. Set validated=True.
  3. Remove the UNVALIDATED_HEURISTIC label.
"""

from typing import Any, Dict

# ---------------------------------------------------------------------------
# Registry entries
# ---------------------------------------------------------------------------

THRESHOLDS: Dict[str, Dict[str, Any]] = {

    # ── Volume spike thresholds ───────────────────────────────────────────
    "volume_spike_medium_x": {
        "value": 3.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": (
            "Originally labelled 'SEBI CASE — cited in multiple adjudication orders'. "
            "No specific order with this exact threshold (3× avg daily volume) was found. "
            "Common practitioner heuristic; not tied to any verified SEBI filing."
        ),
    },
    "volume_spike_high_x": {
        "value": 5.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Same provenance as volume_spike_medium_x.",
    },
    "volume_spike_critical_x": {
        "value": 10.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Same provenance as volume_spike_medium_x.",
    },

    # ── Price z-score thresholds ──────────────────────────────────────────
    "zscore_medium": {
        "value": 4.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": (
            "Originally labelled 'SEBI CASE — 2.5σ cited in multiple orders'. "
            "z-score of 2.5 is a standard statistical outlier threshold (≈1.2% tail); "
            "it is NOT sourced from a specific SEBI order. "
            "Raised from 2.5 to 4.0 after E9 calibration (2026-11-13): "
            "300 synthetic non-manipulated Student-t df=4 series produced a 17% "
            "false-alert rate at 2.5σ; at 4.0σ the rate drops to 4.3% (within the "
            "≤5% budget) while pump detection (12× vol, +9%) remains 100%. "
            "Still UNVALIDATED — not tied to any SEBI order."
        ),
    },
    "zscore_high": {
        "value": 5.5,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": (
            "Originally 3.5. Raised to 5.5 (2026-11-13) to maintain a 1.5-unit "
            "gap above the new zscore_medium of 4.0. UNVALIDATED_HEURISTIC."
        ),
    },
    "zscore_critical": {
        "value": 7.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": (
            "Originally 5.0. Raised to 7.0 (2026-11-13) to maintain a 1.5-unit "
            "gap above the new zscore_high of 5.5. UNVALIDATED_HEURISTIC."
        ),
    },

    # ── Thin-volume pump thresholds ───────────────────────────────────────
    "thin_vol_price_pct": {
        "value": 2.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Practitioner heuristic. Not sourced from any SEBI order.",
    },
    "thin_vol_ratio": {
        "value": 0.5,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Practitioner heuristic. Not sourced from any SEBI order.",
    },

    # ── Momentum reversal (pump-and-dump) ────────────────────────────────
    "pump_runup_3d_pct": {
        "value": 5.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": (
            "Originally labelled 'SEBI CASE' with a reference to 'Sunrise Foods 2019, "
            "Kailash Auto 2018'. Those cases exist in SEBI's orders archive but the "
            "specific 5% run-up threshold was NOT found as a quoted quantitative "
            "criterion in any available order text. Retained as heuristic only."
        ),
    },
    "dump_reversal_pct": {
        "value": 3.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Same provenance as pump_runup_3d_pct.",
    },

    # ── OI concentration thresholds ───────────────────────────────────────
    "oi_conc_medium": {
        "value": 0.65,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Practitioner heuristic. Not sourced from any SEBI order.",
    },
    "oi_conc_high": {
        "value": 0.80,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Same provenance as oi_conc_medium.",
    },

    # ── Sustained volume (multi-day) ──────────────────────────────────────
    "sustained_vol_min_sessions": {
        "value": 3,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Practitioner heuristic: 3+ consecutive sessions of abnormal volume.",
    },
    "sustained_vol_ratio": {
        "value": 2.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Per-session volume must exceed 2× the pre-event baseline avg.",
    },

    # ── General ───────────────────────────────────────────────────────────
    "min_history_days": {
        "value": 10,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Minimum bars required for a meaningful standard deviation estimate.",
    },
    # ── Public-data (T1) detectors — architecture Phase D ─────────────────
    "vdd_volume_z": {
        "value": 3.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Volume–delivery divergence: log-volume z vs peers must be at least this.',
    },
    "vdd_delivery_z": {
        "value": -2.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Volume–delivery divergence: delivery-% z vs peers must be at most this.',
    },
    "bulk_roundtrip_days": {
        "value": 5,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Bulk/block round trip: buy and sell by the same client within this many calendar days.',
    },
    "bulk_roundtrip_min_match": {
        "value": 0.5,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Round trip: the smaller leg must be at least this share of the larger leg.',
    },
    "bulk_everyday_days": {
        "value": 20,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Everyday traders are learned from the deals of this many stored trading days.",
    },
    "bulk_everyday_min_symbols": {
        "value": 5,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Everyday trader: at least this many different stocks traded in the window.",
    },
    "bulk_everyday_min_share": {
        "value": 0.8,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Everyday trader: same-day round trips in at least this share of its deals.",
    },
    "bulk_large_move_pct": {
        "value": 10.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Bulk round trip: a price move of at least this % is extra evidence.",
    },
    "bulk_score_without_evidence": {
        "value": 0.6,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Bulk round trip: highest score without extra evidence (medium severity).",
    },
    "bulk_concentration_min_share": {
        "value": 0.1,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Bulk round trip: one client's round trip of at least this share of the day's volume is (weak) extra evidence.",
    },
    "bulk_concentration_strong_share": {
        "value": 0.25,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Bulk round trip: from this share of the day's volume the concentration evidence is strong.",
    },
    "bulk_concentration_min_match": {
        "value": 0.85,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Concentration counts only when the bought and sold quantities are within 15 % of each other.",
    },
    "bulk_score_concentration_weak": {
        "value": 0.65,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Highest score on concentration alone at the minimum share (medium severity).",
    },
    "bulk_score_concentration_strong": {
        "value": 0.8,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Highest score on concentration alone at the strong share (high severity, never critical).",
    },
    "circuit_max_age_days": {
        "value": 1,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Circuit streak: the last circuit is at most this many trading days before the run.",
    },
    "pump_illiquid_turnover_cr": {
        "value": 10.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Pump lifecycle / circuit streaks only for instruments whose median daily turnover is below this (₹ crore).',
    },
    "pump_accum_volume_z": {
        "value": 1.5,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Accumulation: log-volume z vs peers at least this ...',
    },
    "pump_accum_days": {
        "value": 3,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": '... on at least this many of the last 5 days, with delivery z >= 0 and a quiet price.',
    },
    "pump_markup_return_z_sum": {
        "value": 4.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Markup: sum of the last 5 days' return z vs peers at least this (or 2 upper circuits) ...",
    },
    "pump_markup_volume_z": {
        "value": 2.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": '... with log-volume z vs peers at least this.',
    },
    "pump_distribution_delivery_z": {
        "value": -1.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Distribution: high volume (z >= markup volume z) with delivery z at most this.',
    },
    "pump_collapse_return_z": {
        "value": -2.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Collapse: return z vs peers at most this (or a lower circuit).',
    },
    "pump_timeout_days": {
        "value": 15,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'A non-dormant state with no progress for this many days returns to dormant.',
    },
    "circuit_band_tolerance_pct": {
        "value": 0.25,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "A close at the day's high within this many percentage points of the band counts as an upper circuit.",
    },
    "circuit_streak_window": {
        "value": 10,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Circuit streaks: look-back window in trading days.',
    },
    "circuit_streak_min_hits": {
        "value": 3,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Circuit streaks: upper circuits in the window needed to fire.',
    },
    "circuit_peer_max_rate": {
        "value": 0.1,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Circuit streaks: fire only if the peer group's upper-circuit rate is at most this.",
    },
    "preann_window_days": {
        "value": 5,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Pre-announcement: trading days before the announcement that are tested.',
    },
    "preann_estimation_days": {
        "value": 120,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Pre-announcement: market-model estimation window (trading days, ends before the test window).',
    },
    "preann_t_stat": {
        "value": 2.5,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": 'Pre-announcement: CAR t-statistic at least this ...',
    },
    "preann_volume_z": {
        "value": 2.0,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": '... or mean log-volume z vs peers in the window at least this (with a positive CAR).',
    },
    # ── Derivative detectors (were module constants; same values, now resolvable per segment) ──
    "basis_deviation_threshold": {
        "value": 0.005,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Basis distortion: |futures − fair value| / spot at least this (0.5 %). = BASIS_DEVIATION_THRESHOLD.",
    },
    "oi_concentration_threshold": {
        "value": 0.35,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "OI concentration (advanced): one strike's share of the expiry/type OI at least this. = OI_CONCENTRATION_THRESHOLD.",
    },
    "oi_iv_decoupling_threshold": {
        "value": 0.30,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "OI–IV decoupling: |OI change| and opposite IV move at least this. = OI_IV_DECOUPLING_THRESHOLD.",
    },
    "pin_distance_threshold": {
        "value": 0.005,
        "basis": "UNVALIDATED_HEURISTIC",
        "citation": "none",
        "validated": False,
        "notes": "Option pinning: spot within this share of the max-OI strike (AT MOST — a stricter value is smaller). = PIN_DISTANCE_THRESHOLD.",
    },
}

# ---------------------------------------------------------------------------
# Adaptation limits (build-prompt Phase 6). Only each live detector's firing threshold may adapt, per
# segment (liquidity bucket | instrument type), within [min, max] and at most max_step_pct per change; the
# bounds keep it below its next severity tier. UNVALIDATED_HEURISTIC like the values themselves. Every other
# threshold gets min = max = value (it cannot move). The engine never edits this file: adapted values live
# in the DB (KB events) and are pushed in with set_adapted().
# ---------------------------------------------------------------------------

ADAPTABLE: Dict[str, str] = {        # pattern_type → its firing threshold
    "volume_spike": "volume_spike_medium_x",
    "price_anomaly": "zscore_medium",
    "thin_volume_pump": "thin_vol_price_pct",
    "momentum_reversal": "pump_runup_3d_pct",
    "oi_concentration": "oi_conc_medium",
    "sustained_volume": "sustained_vol_ratio",
    # end-of-day public-data detectors (PublicSignal names)
    "volume_delivery_divergence": "vdd_volume_z",
    "bulk_deal_roundtrip": "bulk_roundtrip_min_match",
    "circuit_streak": "circuit_streak_min_hits",
    "pre_announcement": "preann_t_stat",
    "pump_lifecycle": "pump_markup_return_z_sum",
    # derivative detectors
    "basis_distortion": "basis_deviation_threshold",
    "oi_concentration_advanced": "oi_concentration_threshold",
    "oi_iv_decoupling": "oi_iv_decoupling_threshold",
    "option_pinning": "pin_distance_threshold",
}
# "<=" thresholds fire when the value is AT MOST the threshold: stricter = smaller, near-miss = just above it.
SENSE: Dict[str, str] = {"pin_distance_threshold": "<="}
_LIMITS = {
    "volume_spike_medium_x": (2.0, 4.5),   # high tier is 5.0
    "zscore_medium": (3.0, 5.0),           # high tier is 5.5
    "thin_vol_price_pct": (1.5, 4.0),
    "pump_runup_3d_pct": (3.5, 10.0),
    "oi_conc_medium": (0.5, 0.75),         # high tier is 0.8
    "sustained_vol_ratio": (1.5, 3.0),
    "vdd_volume_z": (2.0, 4.5),
    "bulk_roundtrip_min_match": (0.3, 0.8),
    "circuit_streak_min_hits": (2.0, 5.0),
    "preann_t_stat": (1.8, 4.0),
    "pump_markup_return_z_sum": (3.0, 8.0),
    "basis_deviation_threshold": (0.003, 0.01),
    "oi_concentration_threshold": (0.25, 0.6),
    "oi_iv_decoupling_threshold": (0.2, 0.5),
    "pin_distance_threshold": (0.003, 0.01),
}
for _name, _e in THRESHOLDS.items():
    _lo, _hi = _LIMITS.get(_name, (_e["value"], _e["value"]))
    _e.setdefault("min", _lo)
    _e.setdefault("max", _hi)
    _e.setdefault("max_step_pct", 10.0)
    _e.setdefault("sense", SENSE.get(_name, ">="))

# ---------------------------------------------------------------------------
# Convenience accessors
# ---------------------------------------------------------------------------

import contextvars as _cv  # noqa: E402
from contextlib import contextmanager as _contextmanager  # noqa: E402

_current_segment = _cv.ContextVar("threshold_segment", default=None)
_ADAPTED: Dict[tuple, float] = {}


def base(name: str) -> Any:
    """The base value from this file."""
    return THRESHOLDS[name]["value"]


def get(name: str, segment: str = None) -> Any:
    """Threshold value by name: the active adapted value for the segment (explicit, or the scan's current
    segment) if a human-approved / auto-applied one exists, otherwise the base value. KeyError if unknown."""
    base_value = THRESHOLDS[name]["value"]
    seg = segment if segment is not None else _current_segment.get()
    if seg is not None:
        return _ADAPTED.get((name, seg), base_value)
    return base_value


def set_adapted(mapping: Dict[tuple, float]) -> None:
    """Replace the active adapted values {(name, segment): value} (called by the threshold service)."""
    global _ADAPTED
    _ADAPTED = dict(mapping)


def adapted() -> Dict[tuple, float]:
    return dict(_ADAPTED)


def segment_key(bucket, instrument_type) -> str:
    """A threshold segment: liquidity bucket | instrument type ('unknown' when not known)."""
    return f"{bucket or 'unknown'}|{(instrument_type or 'unknown')}"


@_contextmanager
def segment_context(segment):
    tok = _current_segment.set(segment)
    try:
        yield
    finally:
        _current_segment.reset(tok)


def get_entry(name: str) -> Dict[str, Any]:
    """Return full registry entry by name."""
    return THRESHOLDS[name]


def all_validated() -> bool:
    """True only if every threshold has validated=True (expected: False for now)."""
    return all(v["validated"] for v in THRESHOLDS.values())


def api_view() -> Dict[str, Any]:
    """Return registry in a form suitable for /api/system/detector-status."""
    return {
        "total": len(THRESHOLDS),
        "validated_count": sum(1 for v in THRESHOLDS.values() if v["validated"]),
        "unvalidated_count": sum(1 for v in THRESHOLDS.values() if not v["validated"]),
        "disclaimer": (
            "All thresholds are UNVALIDATED_HEURISTIC. No SEBI order number, date, or URL "
            "has been verified as the source for any numeric threshold in Sentinel. "
            "These are starting points for screening — not findings of manipulation."
        ),
        "thresholds": {
            name: {
                "value": entry["value"],
                "basis": entry["basis"],
                "citation": entry["citation"],
                "validated": entry["validated"],
                "notes": entry["notes"],
            }
            for name, entry in THRESHOLDS.items()
        },
    }

