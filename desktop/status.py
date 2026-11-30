"""
Status-bar data, collected in a worker thread. Returns plain dicts only.
"""
import os


def _fyers_state() -> dict:
    try:
        from app.services import live_service
        st = live_service.connection_status()
        return {"token_valid": bool(st.get("token_valid")), "token_date": st.get("token_date"), "error": None}
    except Exception as e:  # SDK not installed, credentials missing, ...
        return {"token_valid": False, "token_date": None, "error": str(e)}


def _badges(db, include_demo: bool) -> tuple:
    """Sidebar badges: open critical alerts, and open alerts still waiting for a verdict."""
    try:
        from app.db.models import Alert, Verdict
        q = db.query(Alert).filter(Alert.status.in_(("open", "investigating")))
        if not include_demo:
            q = q.filter(Alert.source != "synthetic_demo")
        rows = q.with_entities(Alert.id, Alert.severity).all()
        done = {r[0] for r in db.query(Verdict.alert_id).distinct()}
        return sum(1 for _, sev in rows if sev == "critical"), sum(1 for i, _ in rows if i not in done)
    except Exception:          # the AI tables may not exist in a very old database
        return 0, None


def collect_status() -> dict:
    from app.db.session import SessionLocal, engine
    from app.scheduler import scheduler_status
    from app.services import alerts_service, scan_service

    mode = os.environ.get("SENTINEL_MODE", "live").lower()
    mode = mode if mode in ("live", "demo") else "live"
    db = SessionLocal()
    try:
        last_scan = scan_service.scan_status(db)
        open_alerts = sum(
            alerts_service.list_alerts(db, status=s, page_size=1, include_demo=(mode == "demo"))["total"]
            for s in ("open", "investigating")
        )
        newest_serious = alerts_service.newest_serious_scan_alert(db)
        critical_open, review_pending = _badges(db, mode == "demo")
    finally:
        db.close()

    return {
        "mode": mode,
        "open_alerts": open_alerts,
        "critical_open": critical_open,
        "review_pending": review_pending,
        "newest_serious_alert": newest_serious,
        "db_path": engine.url.database or str(engine.url),
        "scheduler": scheduler_status(),
        "last_scan": last_scan,
        "fyers": _fyers_state(),
    }
