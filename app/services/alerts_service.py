"""
Alert service: listing, detail, lifecycle, SEBI draft SAR, evidence logs and
the legacy spoofing-detection run. Moved out of app/api/alerts_ext.py and
app/api/routes.py; both the HTTP API and the desktop app call these.

Every function returns Pydantic schemas or plain dicts — never ORM rows — so
results are safe to hand to another thread after the session closes.
"""
import logging
from dataclasses import asdict
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.alerts.manager import create_or_update_alert, escalate_alert
from app.alerts.sebi_report import format_sar_as_dict, format_sar_as_text, generate_draft_sar
from app.db.models import Alert, Instrument, Order
from app.detection.evidence import build_evidence_log
from app.detection.spoofing import run_spoofing_detection
from app.schemas.schemas import AlertOut, DraftSAROut, EvidenceLogOut
from app.services.errors import InvalidInput, NotFound, ServiceError

logger = logging.getLogger(__name__)

# Valid source values (Phase 4 provenance)
VALID_SOURCES = {"live_fyers", "eod_history", "synthetic_demo", "backtest"}


def alert_to_out(a: Alert) -> AlertOut:
    source = getattr(a, "source", "live_fyers") or "live_fyers"
    event_date_str = None
    if getattr(a, "event_date", None) is not None:
        try:
            event_date_str = a.event_date.isoformat()
        except Exception:
            pass
    return AlertOut(
        id=a.id,
        instrument_symbol=a.instrument.symbol,
        exchange=a.instrument.exchange,
        pattern_type=a.pattern_type,
        severity=a.severity,
        score=a.score,
        ml_anomaly_score=getattr(a, "ml_anomaly_score", None),
        score_method=getattr(a, "score_method", None) or "rule_only",
        accounts_involved=a.accounts_involved,
        window_start=a.window_start,
        window_end=a.window_end,
        explanation=a.explanation,
        status=a.status,
        escalated_to_sebi=a.escalated_to_sebi,
        # Phase 4 provenance fields
        source=source,
        event_date=event_date_str,
        occurrences=getattr(a, "occurrences", 1) or 1,
        last_seen_at=getattr(a, "last_seen_at", None),
        is_sample_data=(source == "synthetic_demo"),
    )


def _get_alert_row(db: Session, alert_id: str) -> Alert:
    a = db.query(Alert).filter(Alert.id == alert_id).first()
    if not a:
        raise NotFound("Alert not found")
    return a


def list_alerts(
    db: Session,
    severity: Optional[str] = None,
    pattern_type: Optional[str] = None,
    status: Optional[str] = None,
    instrument_id: Optional[str] = None,
    from_dt: Optional[datetime] = None,
    to_dt: Optional[datetime] = None,
    page: int = 1,
    page_size: int = 50,
    source: Optional[str] = None,
    include_demo: bool = False,
) -> dict:
    """
    Filterable, paginated alert listing.

    Phase 4 provenance: synthetic_demo rows are EXCLUDED by default;
    include_demo=True mixes them in, source=synthetic_demo shows only them.
    Returns: { total, page, page_size, source_filter, demo_included, items }
    """
    if source and source not in VALID_SOURCES:
        raise InvalidInput(
            f"Invalid source '{source}'. Must be one of: {sorted(VALID_SOURCES)}"
        )

    q = db.query(Alert).join(Alert.instrument)

    if source:
        q = q.filter(Alert.source == source)
    elif not include_demo:
        q = q.filter(Alert.source != "synthetic_demo")

    if severity:
        q = q.filter(Alert.severity == severity)
    if pattern_type:
        q = q.filter(Alert.pattern_type == pattern_type)
    if status:
        q = q.filter(Alert.status == status)
    if instrument_id:
        q = q.filter(Alert.instrument_id == instrument_id)
    if from_dt:
        q = q.filter(Alert.detected_at >= from_dt)
    if to_dt:
        q = q.filter(Alert.detected_at <= to_dt)

    total = q.count()
    alerts = (
        q.order_by(Alert.detected_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        # Phase 4: tell the client exactly what filter was applied
        "source_filter": source or ("all_except_demo" if not include_demo else "all"),
        "demo_included": include_demo or (source == "synthetic_demo"),
        "items": [alert_to_out(a).model_dump() for a in alerts],
    }


def list_all_alerts(db: Session) -> list[AlertOut]:
    """Legacy /alerts: every alert, newest first, all sources."""
    alerts = db.query(Alert).order_by(Alert.detected_at.desc()).all()
    return [alert_to_out(a) for a in alerts]


def get_alert(db: Session, alert_id: str) -> AlertOut:
    return alert_to_out(_get_alert_row(db, alert_id))


def update_status(db: Session, alert_id: str, new_status: str, notes: str = "") -> AlertOut:
    """
    Lifecycle transition via app.alerts.manager.escalate_alert (not a raw write).
    Valid: open → investigating → escalated → closed; open → closed.
    """
    alert = _get_alert_row(db, alert_id)
    try:
        updated = escalate_alert(db, alert, new_status, notes=notes)
    except ValueError as exc:
        raise InvalidInput(str(exc))
    return alert_to_out(updated)


def generate_sar_draft(db: Session, alert_id: str) -> DraftSAROut:
    """
    Build a SEBI Suspicious Activity Report DRAFT for review, copy or export.
    Read-only: the alert's status is NOT changed and nothing is recorded.
    """
    alert = _get_alert_row(db, alert_id)
    instrument = db.query(Instrument).filter(Instrument.id == alert.instrument_id).first()
    if not instrument:
        raise ServiceError("Alert instrument record missing")
    try:
        sar = generate_draft_sar(alert, instrument)
        sar_dict = format_sar_as_dict(sar)
        sar_dict["text_document"] = format_sar_as_text(sar)
    except Exception as exc:
        raise ServiceError(f"SAR generation failed: {exc}")
    return DraftSAROut(**sar_dict)


def mark_escalated(
    db: Session, alert_id: str, notes: str = "", actor: str = "analyst",
    case_reference: Optional[str] = None,
) -> AlertOut:
    """
    Record that the analyst escalated this alert to SEBI: status → escalated,
    escalated_to_sebi=True, and an [ESCALATION NOTE] audit line on the alert
    (who, case reference if any, notes). Nothing is sent anywhere.
    """
    alert = _get_alert_row(db, alert_id)
    note = f"Marked escalated to SEBI by {actor}"
    if case_reference:
        note += f" (SAR draft {case_reference})"
    if notes.strip():
        note += f": {notes.strip()}"
    updated = escalate_alert(db, alert, "escalated", notes=note)
    logger.info("Alert %s marked escalated to SEBI by %s", alert_id, actor)
    return alert_to_out(updated)


def escalate_to_sebi(db: Session, alert_id: str, mark_escalated_flag: bool = False) -> DraftSAROut:
    """
    API helper: the SAR draft, and only if mark_escalated_flag is True also
    the status change (see mark_escalated). Default: no side effects.
    """
    draft = generate_sar_draft(db, alert_id)
    if mark_escalated_flag:
        mark_escalated(db, alert_id, actor="api", case_reference=draft.case_reference)
    return draft


def get_evidence_log(db: Session, alert_id: str, accessed_by: str = "system") -> EvidenceLogOut:
    """Exact order-level records behind an alert (every access is audited)."""
    alert = _get_alert_row(db, alert_id)
    return EvidenceLogOut.model_validate(asdict(build_evidence_log(db, alert, accessed_by=accessed_by)))


def run_spoofing(db: Session, instrument_id: str, window_minutes: int = 15) -> list[AlertOut]:
    """
    Run the spoofing/layering detector over all stored orders for one
    instrument and persist alerts through create_or_update_alert (dedup,
    event_date and escalation tier applied).
    """
    instrument = db.query(Instrument).filter(Instrument.id == instrument_id).first()
    if not instrument:
        raise NotFound("Instrument not found")

    orders = db.query(Order).filter(Order.instrument_id == instrument.id).all()
    signals = run_spoofing_detection(orders, instrument, window_minutes)

    created = []
    for sig in signals:
        alert, _action = create_or_update_alert(
            db=db,
            instrument=instrument,
            pattern_type="spoofing_layering",
            score=sig.score,
            severity=sig.severity,
            accounts_involved=[sig.account_id],
            window_start=sig.window_start,
            window_end=sig.window_end,
            explanation=sig.explanation,
        )
        if alert is not None:
            created.append(alert)
    return [alert_to_out(a) for a in created]
