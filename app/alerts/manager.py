"""
Alert Manager — Deduplication, Escalation, and Lifecycle
==========================================================

Converts raw detector signals (from any phase) into persisted Alert rows,
deduplicates repeated signals for the same instrument/pattern, and manages
the escalation tier logic.

Escalation tiers
-----------------
  TIER 1 (score >= 0.45, severity "medium" or above):
    Alert created and assigned to internal analyst queue (status="open").

  TIER 2 (score >= 0.70, severity "high"):
    Alert flagged for supervisor review (status="open", escalation_tier=2).
    SLA: must be reviewed within 2 business days per SEBI circular
    CIR/MRD/DP/30/2010 on surveillance obligations.
    Label: HEURISTIC threshold — SEBI does not specify a numeric score
    cutoff; 0.70 is a project-internal starting point.

  TIER 3 (score >= 0.85, severity "critical"):
    Alert marked for SEBI referral draft generation (status="open",
    escalation_tier=3, escalated_to_sebi=False → analyst drafts the SAR).
    The system does NOT auto-file with SEBI — it prepares the draft
    and requires human sign-off before submission.
    Label: HEURISTIC.

Deduplication
--------------
A new signal for (instrument, pattern_type) is suppressed if an OPEN alert
already exists for the same instrument AND pattern with a window that
overlaps the current window. This prevents the same manipulation episode
from generating hundreds of alerts across rolling windows.

Suppression window: DEDUP_WINDOW_HOURS = 4
  A new alert for the same (instrument, pattern_type) is suppressed if
  an open alert was created within the last 4 hours.
  Label: HEURISTIC — needs tuning based on typical episode durations.

If the new signal has a HIGHER score than the existing open alert, the
existing alert's score is updated upward (escalation update, not a new row).
This ensures the highest-severity observation for an episode is preserved.

HARD RULE #1: alerts are NOT created from synthetic signals. The caller
is responsible for passing real detector output. The manager raises if
passed a None signal.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import pytz
from sqlalchemy.exc import IntegrityError

from app.db.models import Alert, Instrument

_IST = pytz.timezone("Asia/Kolkata")


def _derive_event_date(window_start: datetime):
    """Return the IST trading date for a given UTC (or naive) window_start.

    Rule: treat naive datetimes as UTC, convert to IST, return the .date().
    This is the canonical event_date for all Alert rows.
    """
    if window_start.tzinfo is None:
        # Assume UTC
        dt_utc = window_start.replace(tzinfo=timezone.utc)
    else:
        dt_utc = window_start.astimezone(timezone.utc)
    return dt_utc.astimezone(_IST).date()

logger = logging.getLogger(__name__)

# ── Escalation thresholds ─────────────────────────────────────────────────────

TIER_1_SCORE: float = 0.45   # HEURISTIC
TIER_2_SCORE: float = 0.70   # HEURISTIC
TIER_3_SCORE: float = 0.85   # HEURISTIC

# ── Deduplication ─────────────────────────────────────────────────────────────

DEDUP_WINDOW_HOURS: int = 4  # HEURISTIC


def _escalation_tier(score: float, severity: str) -> int:
    """Return 1, 2, or 3 based on score and severity."""
    if score >= TIER_3_SCORE or severity == "critical":
        return 3
    if score >= TIER_2_SCORE or severity == "high":
        return 2
    return 1


def find_existing_open_alert(
    db,
    instrument_id: str,
    pattern_type: str,
    dedup_window_hours: int = DEDUP_WINDOW_HOURS,
) -> Optional[Alert]:
    """
    Returns the most recent open alert for (instrument, pattern_type)
    within the deduplication window, or None if no such alert exists.

    HARD RULE #1: raises TypeError if db is None.
    """
    if db is None:
        raise TypeError(
            "find_existing_open_alert: db session is None. "
            "Pass a live SQLAlchemy session."
        )

    cutoff = datetime.utcnow() - timedelta(hours=dedup_window_hours)
    return (
        db.query(Alert)
        .filter(
            Alert.instrument_id == instrument_id,
            Alert.pattern_type == pattern_type,
            Alert.status.in_(["open", "investigating"]),
            Alert.detected_at >= cutoff,
        )
        .order_by(Alert.detected_at.desc())
        .first()
    )


def create_or_update_alert(
    db,
    instrument: Instrument,
    pattern_type: str,
    score: float,
    severity: str,
    accounts_involved: list[str],
    window_start: datetime,
    window_end: datetime,
    explanation: str,
    event_date=None,         # optional override; derived from window_start if None
    ml_anomaly_score=None,   # optional rule-score-rescaling output
    score_method: str = "rule_only",
    source: str = "batch",
) -> tuple[Alert, str]:
    """
    Creates a new Alert or updates an existing open one via deduplication.

    Parameters
    ----------
    db
        Active SQLAlchemy session.
    instrument
        The Instrument DB row for the flagged instrument.
    pattern_type
        String identifying the detector: "circular_trading", "coordinated_pump",
        "oi_concentration", "oi_iv_decoupling", "basis_distortion",
        "option_pinning", "spoofing_layering".
    score
        Composite anomaly score in [0, 1].
    severity
        "low" | "medium" | "high" | "critical".
    accounts_involved
        List of account IDs associated with the signal.
    window_start, window_end
        The detection window boundaries.
    explanation
        Human-readable reasoning string (HARD RULE #3).

    Returns
    -------
    (Alert, action)
        action = "created" | "updated_score" | "suppressed"
        "suppressed" means the alert was below TIER_1_SCORE and not persisted.
    """
    if explanation is None or explanation.strip() == "":
        raise ValueError(
            "create_or_update_alert: explanation is required (HARD RULE #3). "
            "Every alert must have a human-readable explanation."
        )

    from app.services import live_guard
    if not live_guard.allowed(instrument.symbol):    # synthetic / test symbols never reach a live DB
        logger.warning("Live mode: alert for non-live symbol %s not written", instrument.symbol)
        return None, "refused_synthetic"

    if score < TIER_1_SCORE:
        logger.debug(
            "Alert suppressed: score %.3f < TIER_1_SCORE %.2f for %s/%s",
            score, TIER_1_SCORE, instrument.symbol, pattern_type
        )
        return None, "suppressed"

    tier = _escalation_tier(score, severity)
    effective_event_date = event_date if event_date is not None else _derive_event_date(window_start)

    def _same_day_row():
        # The DB enforces UNIQUE(instrument_id, pattern_type, event_date).
        return (
            db.query(Alert)
            .filter(
                Alert.instrument_id == instrument.id,
                Alert.pattern_type == pattern_type,
                Alert.event_date == effective_event_date,
            )
            .first()
        )

    same_day_update = event_date is not None
    if same_day_update:
        existing = _same_day_row()
    else:
        existing = find_existing_open_alert(db, instrument.id, pattern_type)
        if existing is None:
            # No open alert within the dedup window, but a row for this trading
            # day may still exist (closed, or detected > DEDUP_WINDOW_HOURS ago).
            # Inserting would violate the unique constraint, so update it instead.
            existing = _same_day_row()
            same_day_update = existing is not None

    if existing is not None:
        if same_day_update:
            improved = score > existing.score
            existing.last_seen_at = datetime.utcnow()
            existing.occurrences = (existing.occurrences or 1) + 1
            if improved:
                existing.score = round(score, 4)
                existing.severity = severity
                existing.explanation = f"[TIER {tier}] {explanation}"
            if ml_anomaly_score is not None:
                existing.ml_anomaly_score = ml_anomaly_score
                existing.score_method = score_method
            db.commit()
            db.refresh(existing)
            _snapshot(db, existing, instrument)
            return existing, "updated_score" if improved else "deduplicated"
        if score > existing.score:
            # Score update — the new observation is more severe
            old_score = existing.score
            existing.score = round(score, 4)
            existing.severity = severity
            existing.explanation = f"[TIER {tier}] {explanation}"
            existing.window_end = window_end
            # Merge account lists (union, dedup)
            merged = list(set(
                (existing.accounts_involved or []) + accounts_involved
            ))
            existing.accounts_involved = merged
            db.commit()
            db.refresh(existing)
            _snapshot(db, existing, instrument)
            logger.info(
                "Alert %s score updated: %.3f → %.3f for %s/%s (tier %d)",
                existing.id, old_score, score, instrument.symbol, pattern_type, tier
            )
            return existing, "updated_score"
        else:
            logger.debug(
                "Alert deduplicated: existing %s (score %.3f) >= new %.3f for %s/%s",
                existing.id, existing.score, score, instrument.symbol, pattern_type
            )
            return existing, "deduplicated"

    # No existing open alert — create new
    alert = Alert(
        instrument_id=instrument.id,
        pattern_type=pattern_type,
        severity=severity,
        score=round(score, 4),
        accounts_involved=accounts_involved,
        window_start=window_start,
        window_end=window_end,
        event_date=effective_event_date,
        explanation=f"[TIER {tier}] {explanation}",
        status="open",
        escalated_to_sebi=False,
        ml_anomaly_score=ml_anomaly_score,
        score_method=score_method,
        source=source,
    )
    db.add(alert)
    try:
        db.commit()
    except IntegrityError:
        # Concurrent insert: another thread/process already created the same
        # (instrument_id, pattern_type, event_date) row between our SELECT and
        # INSERT.  Roll back and return the existing row — this is correct
        # behaviour, not an error.
        db.rollback()
        existing = _same_day_row()
        if existing is not None:
            existing.occurrences = (existing.occurrences or 1) + 1
            existing.last_seen_at = datetime.utcnow()
            db.commit()
            db.refresh(existing)
            logger.info(
                "Alert %s deduplicated via IntegrityError catch for %s/%s",
                existing.id, instrument.symbol, pattern_type,
            )
            return existing, "deduplicated"
        # Extremely unlikely: row vanished between our rollback and re-query
        raise

    db.refresh(alert)
    logger.info(
        "Alert created: %s (tier=%d, score=%.3f, severity=%s) for %s/%s",
        alert.id, tier, score, severity, instrument.symbol, pattern_type
    )
    _snapshot(db, alert, instrument, score=True)
    return alert, "created"


def _snapshot(db, alert, instrument, score: bool = False) -> None:
    """Freeze the AI feature snapshot (first one kept; later ones go to its history) and, for a new alert,
    store the AI assessment. Only AI columns are written; never breaks alerting."""
    try:
        from app.services.ai_snapshot import snapshot_alert
        snapshot_alert(db, alert, instrument)
        if score:
            from app.services import ai_service
            ai_service.score_alert(db, alert.id)
    except Exception as e:  # the alert itself is already committed; learning simply lacks this snapshot
        db.rollback()
        logger.warning("Feature snapshot failed for alert %s: %s", getattr(alert, "id", "?"), e)


VALID_STATUSES = ("open", "investigating", "escalated", "closed")
# Allowed lifecycle moves (console workflow + reopen).
TRANSITIONS = {
    "open": ("investigating", "closed"),
    "investigating": ("escalated", "closed"),
    "escalated": ("closed",),
    "closed": ("open",),
}
CLOSE_OUTCOMES = ("confirmed_manipulation", "false_positive", "inconclusive")
MIN_REASON_CHARS = 20


def allowed_transitions(status: Optional[str]) -> tuple:
    return TRANSITIONS.get(status or "open", ())


def escalate_alert(
    db, alert: Alert, new_status: str, notes: str = "", actor: str = "system",
    outcome: Optional[str] = None,
) -> Alert:
    """
    Move an alert to a new lifecycle status — the ONLY place status changes.

    Rules (raise ValueError otherwise):
      open → investigating | closed;  investigating → escalated | closed;
      escalated → closed;  closed → open (reopen)
      `notes` is the reason: at least MIN_REASON_CHARS characters, always.
      → closed requires `outcome` in CLOSE_OUTCOMES (it is stored on the
      event and becomes a Phase 3 verdict); other moves must not pass one.
    Each change writes one AlertStatusEvent row (the status audit trail).
    Nothing is appended to Alert.explanation any more.

    HARD RULE #1: raises if alert or db is None.
    """
    from app.db.models import AlertStatusEvent

    if alert is None:
        raise ValueError("escalate_alert: alert is None.")
    if db is None:
        raise TypeError("escalate_alert: db is None.")
    if new_status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{new_status}'. Must be one of: {list(VALID_STATUSES)}")

    old_status = alert.status or "open"
    if new_status not in allowed_transitions(old_status):
        allowed = ", ".join(allowed_transitions(old_status)) or "none"
        raise ValueError(f"Cannot move an alert from '{old_status}' to '{new_status}'. Allowed: {allowed}.")
    reason = (notes or "").strip()
    if len(reason) < MIN_REASON_CHARS:
        raise ValueError(f"A reason of at least {MIN_REASON_CHARS} characters is required for every status change.")
    if new_status == "closed":
        if outcome not in CLOSE_OUTCOMES:
            raise ValueError(f"Closing an alert requires an outcome: one of {list(CLOSE_OUTCOMES)}.")
    elif outcome is not None:
        raise ValueError("An outcome is only recorded when closing an alert.")

    alert.status = new_status
    if new_status == "escalated":
        alert.escalated_to_sebi = True
    ev = AlertStatusEvent(
        alert_id=alert.id, kind="transition", from_status=old_status, to_status=new_status,
        reason=reason, outcome=outcome, actor=actor or "system",
    )
    db.add(ev)
    db.commit()
    if outcome is not None:   # the closing outcome is an analyst verdict for Nirikshak AI
        from app.services.verdict_service import verdict_from_status_event
        verdict_from_status_event(db, ev)
    db.refresh(alert)
    logger.info("Alert %s status: %s → %s by %s%s", alert.id, old_status, new_status, actor,
                f" (outcome {outcome})" if outcome else "")
    return alert
