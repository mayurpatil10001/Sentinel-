"""
Audit service: the evidence-access log. Moved out of app/api/audit.py.
"""
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session

from app.schemas.schemas import AccessLogEntryOut
from app.security.access_log import EvidenceAccessLog


def list_evidence_access(
    db: Session,
    alert_id: Optional[str] = None,
    from_dt: Optional[datetime] = None,
    to_dt: Optional[datetime] = None,
    page: int = 1,
    page_size: int = 100,
) -> dict:
    """
    Filterable evidence-access audit log: { total, page, page_size, items }.
    Every row is a real EvidenceAccessLog row, written by build_evidence_log()
    each time alert evidence is pulled.
    """
    q = db.query(EvidenceAccessLog)
    if alert_id:
        q = q.filter(EvidenceAccessLog.alert_id == alert_id)
    if from_dt:
        q = q.filter(EvidenceAccessLog.accessed_at >= from_dt)
    if to_dt:
        q = q.filter(EvidenceAccessLog.accessed_at <= to_dt)

    total = q.count()
    rows = (
        q.order_by(EvidenceAccessLog.accessed_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    items = [
        AccessLogEntryOut(
            id=r.id,
            alert_id=r.alert_id,
            accessed_by=r.accessed_by,
            accessed_at=r.accessed_at.isoformat() if r.accessed_at else "",
            used_raw_ids=r.used_raw_ids,
            evidence_row_count=r.evidence_row_count,
            source_ip=r.source_ip,
        ).model_dump()
        for r in rows
    ]
    return {"total": total, "page": page, "page_size": page_size, "items": items}
