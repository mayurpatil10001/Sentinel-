"""
app/api/reports.py
==================
GET /api/reports/watch       — Manipulation Watch Report for last N days
GET /api/reports/watch/html  — same report as a plain HTML page
Thin wrappers over app/services/reports_service.py.
"""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.services import presentation_service, reports_service

router = APIRouter(prefix="/api/reports", tags=["reports"])


@router.get("/watch")
def get_watch_report(
    days: int = Query(3, ge=1, le=30, description="Lookback window in calendar days"),
    source: Optional[str] = Query(
        None,
        description="Filter by source (live_fyers|eod_history|backtest|synthetic_demo). "
                    "Default excludes synthetic_demo.",
    ),
    db: Session = Depends(get_db),
) -> dict:
    """
    Manipulation Watch Report for the last `days` calendar days, grouped by
    severity, with provenance and limitations always included.
    """
    return presentation_service.masker(db)(reports_service.build_watch_report(db, days=days, source_filter=source))


@router.get("/watch/html", response_class=HTMLResponse)
def get_watch_report_html(
    days: int = Query(3, ge=1, le=30),
    source: Optional[str] = Query(None),
    db: Session = Depends(get_db),
):
    """Same report as a minimal, print-ready HTML page. All numbers come from DB rows."""
    report = presentation_service.masker(db)(reports_service.build_watch_report(db, days=days, source_filter=source))
    return HTMLResponse(content=reports_service.render_watch_report_html(report), status_code=200)
