"""
app/api/live_detect.py  —  Real-time manipulation detection endpoints.
Thin wrappers over app/services/scan_service.py (which owns the scan lock).

POST /api/live/scan          — scan top watchlist, return fresh detections
POST /api/live/scan/{symbol} — single symbol on-demand
GET  /api/live/scan/status   — last scan summary (backed by scan_runs table)
GET  /api/live/scan/runs     — recent scan_runs rows
GET  /api/live/heatmap       — anomaly scores for all instruments
"""
from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.security.api_auth import require_api_key
from app.services import scan_service

router = APIRouter(prefix="/api/live", tags=["live-detect"])


@router.get("/scan/status")
def scan_status(db: Session = Depends(get_db)):
    """Last scan summary (scan_runs table) + in-process running flag."""
    return scan_service.scan_status(db)


@router.get("/scan/runs")
def scan_runs(limit: int = Query(default=20, le=100), db: Session = Depends(get_db)):
    """Recent scan_runs rows — the full scheduler activity log."""
    return scan_service.scan_runs(db, limit)


@router.post("/scan", dependencies=[Depends(require_api_key)])
def run_scan(
    max_symbols: int = Query(default=10, le=26, description="Max symbols to scan"),
    db: Session = Depends(get_db),
):
    """Run a manipulation scan on live/last-session market data (one at a time)."""
    return scan_service.run_watchlist_scan(db, scan_service.SCAN_WATCHLIST[:max_symbols], mode="manual")


@router.post("/scan/{symbol}", dependencies=[Depends(require_api_key)])
def scan_symbol(symbol: str, db: Session = Depends(get_db)):
    """On-demand scan for a single symbol. Example: POST /api/live/scan/RELIANCE"""
    return scan_service.scan_symbol(db, symbol)


@router.get("/heatmap")
def heatmap(db: Session = Depends(get_db)):
    """Anomaly scores for all instruments — used by dashboard heatmap."""
    return scan_service.heatmap(db)
