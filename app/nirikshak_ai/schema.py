"""
Feature schema for verdict learning (build-prompt Phase 3), versioned.

v1 = the 20 detector features of app/ml/features.py (FEATURE_NAMES) + the alert's rule score and severity
+ context features (liquidity bucket one-hot, normalised days to expiry, session time sin/cos, weekday,
live/demo flag) + the latest L1 peer residuals and CUSUM values of the instrument + the L3 anomaly score
and z (architecture: "snapshot L1 residuals and L3 scores into alert_features"). Missing values are NaN
(masked downstream), never 0. Pure NumPy/stdlib: the service layer gathers the inputs.
"""
from __future__ import annotations

import math

import numpy as np

from app.nirikshak_ai.normality.cusum import NAMES as CUSUM_NAMES
from app.nirikshak_ai.normality.features import FEATURES as L1_FEATURES

SCHEMA_VERSION = 3          # v2 = v1 + the feature-library catalogue (architecture Phase H); v3 = v2 + network / fingerprint / forecast
DETECTOR_FEATURES = (
    "circular_trading_score", "circular_cycle_length_norm", "circular_net_position", "circular_is_illiquid",
    "pump_score", "pump_num_accounts_norm", "pump_volume_multiple_norm", "pump_dormancy_fraction",
    "oi_concentration_score", "oi_concentration_ratio", "oi_moneyness_abs_norm", "oi_decoupling_score",
    "basis_score", "basis_deviation_pct_norm", "basis_direction", "pinning_score", "pinning_dte_urgency",
    "pinning_oi_dominance_norm", "num_detector_types_firing_norm", "max_single_score",
)
LIQUIDITY_BUCKETS = ("thin", "illiquid", "mid", "liquid")
REAL_SOURCES = ("live_fyers", "live_upstox", "eod_history", "eod_daily")      # anything else (synthetic_demo, batch, tests) is demo data


def is_demo_source(source) -> bool:
    return source not in REAL_SOURCES
SEVERITY = {"low": 0.25, "medium": 0.5, "high": 0.75, "critical": 1.0}
# the detector-feature slot an alert's own score fills, by pattern_type
PATTERN_SLOT = {"circular_trading": "circular_trading_score", "coordinated_pump": "pump_score",
                "oi_concentration": "oi_concentration_score", "oi_manipulation": "oi_concentration_score",
                "oi_iv_decoupling": "oi_decoupling_score", "basis_distortion": "basis_score",
                "option_pinning": "pinning_score"}

FEATURE_NAMES_V1 = (
    DETECTOR_FEATURES + ("rule_score", "severity_ordinal")
    + tuple(f"liquidity_{b}" for b in LIQUIDITY_BUCKETS)
    + ("dte_norm", "session_sin", "session_cos", "weekday_norm", "is_demo")
    + tuple(f"l1_{f}_pz" for f in L1_FEATURES) + tuple(f"l1_{c}" for c in CUSUM_NAMES)
    + ("l3_anomaly_score", "l3_anomaly_z")
)
from app.nirikshak_ai.feature_library import CATALOGUE, CATALOGUE_V2  # noqa: E402

FEATURE_NAMES_V2 = FEATURE_NAMES_V1 + CATALOGUE_V2
FEATURE_NAMES = FEATURE_NAMES_V1 + CATALOGUE
SCHEMAS = {1: FEATURE_NAMES_V1, 2: FEATURE_NAMES_V2, 3: FEATURE_NAMES}


def liquidity_bucket(avg_daily_volume) -> str | None:
    if avg_daily_volume is None or (isinstance(avg_daily_volume, float) and math.isnan(avg_daily_volume)):
        return None
    v = float(avg_daily_volume)
    return "thin" if v < 1e5 else "illiquid" if v < 1e6 else "mid" if v < 1e7 else "liquid"


def build_vector(pattern_type: str, score: float, severity: str, context: dict, l1: dict, l3: dict,
                 lib: dict | None = None) -> list:
    """
    context: liquidity_bucket, days_to_expiry, minute_of_session (0..375), weekday (0..4), source
    l1:      {feature_pz / cusum name: value}   l3: {anomaly_score, anomaly_z}
    Returns floats aligned with FEATURE_NAMES_V1; NaN where unknown.
    """
    v = dict.fromkeys(FEATURE_NAMES, float("nan"))
    for k, val in (lib or {}).items():
        if k in v and val is not None:
            v[k] = float(val)
    slot = PATTERN_SLOT.get(pattern_type)
    if slot:
        v[slot] = float(score)
        v["num_detector_types_firing_norm"] = 1.0 / 6.0
    v["max_single_score"] = float(score)
    v["rule_score"] = float(score)
    v["severity_ordinal"] = SEVERITY.get(severity, float("nan"))
    b = context.get("liquidity_bucket")
    if b in LIQUIDITY_BUCKETS:
        for x in LIQUIDITY_BUCKETS:
            v[f"liquidity_{x}"] = 1.0 if x == b else 0.0
    dte = context.get("days_to_expiry")
    if dte is not None:
        v["dte_norm"] = min(max(float(dte), 0.0), 90.0) / 90.0
    m = context.get("minute_of_session")
    if m is not None:
        ang = 2 * math.pi * float(m) / 375.0
        v["session_sin"], v["session_cos"] = math.sin(ang), math.cos(ang)
    if context.get("weekday") is not None:
        v["weekday_norm"] = float(context["weekday"]) / 4.0
    v["is_demo"] = 1.0 if is_demo_source(context.get("source")) else 0.0
    for f in L1_FEATURES:
        if f"{f}_pz" in l1:
            v[f"l1_{f}_pz"] = float(l1[f"{f}_pz"])
    for c in CUSUM_NAMES:
        if c in l1:
            v[f"l1_{c}"] = float(l1[c])
    for k in ("anomaly_score", "anomaly_z"):
        if l3.get(k) is not None:
            v[f"l3_{k}"] = float(l3[k])
    return [float(v[n]) if v[n] is not None else float("nan") for n in FEATURE_NAMES]


def upgrade(names, values, to_version: int = SCHEMA_VERSION) -> np.ndarray:
    """Migration hook: map a stored snapshot onto schema `to_version`; features it lacks become NaN (masked)."""
    target = SCHEMAS[to_version]
    have = dict(zip(names, values))
    return np.array([np.nan if have.get(n) is None else float(have[n]) for n in target], dtype=float)
