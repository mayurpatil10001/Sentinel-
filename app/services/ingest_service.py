"""Public-data (T1) ingest status for the Sources view: freshness, gate status, row counts."""
from __future__ import annotations

from typing import Optional

from app.ingest.sources import LEARNING_SOURCES, SOURCES, UNAVAILABLE
from app.ingest.state import IngestState


def source_overview(platform=None) -> dict:
    """
    One row per public source. Plain dicts only (safe to pass to the UI thread).
    Never raises for a missing data directory: an empty store reports "no data yet".
    """
    if platform is None:
        from app.platform.profile import get_platform
        platform = get_platform()
    state = IngestState(platform.data_dir)
    rows = []
    for name, src in SOURCES.items():
        results = state.results(name)
        last: Optional[dict] = results[-1] if results else None
        stored = platform.market_store.dates(name)
        status = state.status(name)
        failed = [c["check"] for c in (last or {}).get("checks", []) if not c["passed"]]
        rows.append({
            "source": name,
            "description": src.description,
            "history": "daily files" if src.history == "dated" else "latest only",
            "latest_day": stored[-1].isoformat() if stored else None,
            "days_stored": len(stored),
            "rows_latest": next((r["rows"] for r in reversed(results) if r["passed"]), None),
            "last_checked_day": last["day"].isoformat() if last else None,
            "gate": ("no data yet" if last is None else "passed" if last["passed"]
                     else "failed: " + ", ".join(failed)),
            "days_failed": sum(1 for r in results if not r["passed"]),
            "availability": (status or {}).get("state", "not fetched yet"),
            "availability_detail": (status or {}).get("detail", ""),
            "used_for_learning": name in LEARNING_SOURCES,
        })
    rows += [{"source": name, "description": why, "history": "—", "latest_day": None, "days_stored": 0, "rows_latest": None,
              "last_checked_day": None, "gate": "not used", "days_failed": 0, "availability": "unavailable",
              "availability_detail": why, "used_for_learning": False} for name, why in UNAVAILABLE.items()]
    return {"profile": platform.profile, "data_dir": str(platform.data_dir), "sources": rows}
