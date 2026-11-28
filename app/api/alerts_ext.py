"""
app/api/alerts_ext.py
=====================
Extended alert endpoints (thin wrappers over app/services/alerts_service.py):

  GET    /api/alerts                    — filterable, paginated
  GET    /api/alerts/{id}               — single alert detail
  PATCH  /api/alerts/{id}/status        — lifecycle transition via alert manager
  POST   /api/alerts/{id}/escalate-to-sebi — generate real SEBI SAR draft

Phase 4: provenance filtering
  - ?source=live_fyers|eod_history|synthetic_demo|backtest filters by source.
  - By default, synthetic_demo rows are EXCLUDED (they are seeded demo data,
    not real detections). Pass ?source=synthetic_demo or ?include_demo=true to
    include them. Every synthetic_demo row is marked with is_sample_data=True.
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.schemas.schemas import AlertOut, DraftSAROut
from app.security.api_auth import require_api_key
from app.services import alerts_service

router = APIRouter(prefix="/api/alerts", tags=["alerts"])


@router.get("", response_model=dict)
def list_alerts_filtered(
    severity: Optional[str] = Query(None, description="low|medium|high|critical"),
    pattern_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None, description="open|investigating|escalated|closed"),
    instrument_id: Optional[str] = Query(None),
    from_dt: Optional[datetime] = Query(None, description="ISO8601 datetime"),
    to_dt: Optional[datetime] = Query(None, description="ISO8601 datetime"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    source: Optional[str] = Query(
        None,
        description=(
            "Filter by data provenance: live_fyers|eod_history|synthetic_demo|backtest. "
            "By default, synthetic_demo rows are excluded (they are seeded demo data, "
            "not real detections). Pass ?source=synthetic_demo to see only demo data, "
            "or ?include_demo=true to mix demo with real."
        ),
    ),
    include_demo: bool = Query(
        False,
        description="Include synthetic_demo rows alongside real data. Default false.",
    ),
    db: Session = Depends(get_db),
):
    """
    Filterable, paginated alert listing. All filters are optional.
    Returns: { total, page, page_size, source_filter, items: [AlertOut] }
    synthetic_demo rows are excluded unless requested (Phase 4 provenance).
    """
    return alerts_service.list_alerts(
        db, severity=severity, pattern_type=pattern_type, status=status,
        instrument_id=instrument_id, from_dt=from_dt, to_dt=to_dt,
        page=page, page_size=page_size, source=source, include_demo=include_demo,
    )


@router.get("/{alert_id}", response_model=AlertOut)
def get_alert(alert_id: str, db: Session = Depends(get_db)):
    """Single alert detail by ID."""
    return alerts_service.get_alert(db, alert_id)


class StatusUpdate(BaseModel):
    new_status: str   # open | investigating | escalated | closed
    notes: str = ""


@router.patch("/{alert_id}/status", response_model=AlertOut, dependencies=[Depends(require_api_key)])
def update_alert_status(alert_id: str, body: StatusUpdate, db: Session = Depends(get_db)):
    """
    Transition an alert's lifecycle status via app.alerts.manager (not a raw DB write).
    Valid transitions: open → investigating → escalated → closed; open → closed.
    """
    return alerts_service.update_status(db, alert_id, body.new_status, notes=body.notes)


@router.post("/{alert_id}/escalate-to-sebi", response_model=DraftSAROut, dependencies=[Depends(require_api_key)])
def escalate_to_sebi(
    alert_id: str,
    mark_escalated: bool = Query(
        False,
        description="Default false: only build the draft (no status change). "
                    "true: also set status=escalated and record an escalation note.",
    ),
    db: Session = Depends(get_db),
):
    """
    Generate a SEBI Suspicious Activity Report DRAFT for this alert.
    Viewing a draft never changes the alert; pass ?mark_escalated=true to record
    the escalation. Nothing is ever filed with SEBI by this system.
    """
    return alerts_service.escalate_to_sebi(db, alert_id, mark_escalated_flag=mark_escalated)
