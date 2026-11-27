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


def collect_status() -> dict:
    from app.db.session import SessionLocal, engine
    from app.scheduler import scheduler_status
    from app.services import scan_service

    db = SessionLocal()
    try:
        last_scan = scan_service.scan_status(db)
    finally:
        db.close()

    mode = os.environ.get("SENTINEL_MODE", "live").lower()
    return {
        "mode": mode if mode in ("live", "demo") else "live",
        "db_path": engine.url.database or str(engine.url),
        "scheduler": scheduler_status(),
        "last_scan": last_scan,
        "fyers": _fyers_state(),
    }
