"""
app/api/audit.py
================
GET /api/audit/evidence-access  — real EvidenceAccessLog query
Thin wrapper over app/services/audit_service.py.
"""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.security.api_auth import require_api_key
from app.services import audit_service

router = APIRouter(prefix="/api/audit", tags=["audit"])


@router.get("/evidence-access", response_model=dict, dependencies=[Depends(require_api_key)])
def list_evidence_access(
    alert_id: Optional[str] = Query(None),
    from_dt: Optional[datetime] = Query(None, description="ISO8601 datetime"),
    to_dt: Optional[datetime] = Query(None, description="ISO8601 datetime"),
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    """
    Filterable evidence-access audit log: { total, page, page_size, items }.
    The complete audit trail of who pulled which alert's evidence and when.
    """
    return audit_service.list_evidence_access(
        db, alert_id=alert_id, from_dt=from_dt, to_dt=to_dt, page=page, page_size=page_size,
    )
