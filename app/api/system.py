"""
app/api/system.py
=================
GET /api/system/data-sources       — real circuit-breaker state per ingest source
GET /api/system/detector-status    — real thresholds + validation status per detector
GET /api/system/engineering-health — real test/stress numbers (from persisted JSON)
GET /api/system/mode               — live / demo
Thin wrappers over app/services/system_service.py.
"""
from fastapi import APIRouter

from app.services import system_service

router = APIRouter(prefix="/api/system", tags=["system"])


@router.get("/data-sources")
def get_data_sources():
    """Real-time status of every ingest source (circuit breakers, Fyers token)."""
    return system_service.data_sources()


@router.get("/detector-status")
def get_detector_status():
    """Real threshold values + validation status for all 6 detectors."""
    return system_service.detector_status()


@router.get("/engineering-health")
def get_engineering_health():
    """Persisted real test-run numbers, or no_test_run_recorded. Never fabricated."""
    return system_service.engineering_health()


@router.get("/mode")
def get_mode():
    """Current operational mode: 'live' or 'demo' (SENTINEL_MODE)."""
    return system_service.mode()
