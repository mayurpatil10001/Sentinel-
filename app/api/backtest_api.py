"""
app/api/backtest_api.py
=======================
GET /api/backtest/results  — real content from backtest/results/*.json
                             and key sections of backtest/REPORT.md
Thin wrapper over app/services/backtest_service.py.
"""
from fastapi import APIRouter

from app.services import backtest_service

router = APIRouter(prefix="/api/backtest", tags=["backtest"])


@router.get("/results")
def get_backtest_results():
    """
    Per-case, per-detector hit/miss/untestable results with reasons.
    No summarization into a single score — honest granularity preserved.
    """
    return backtest_service.get_results()
