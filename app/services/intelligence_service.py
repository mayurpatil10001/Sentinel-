"""
The daily intelligence steps (network, fingerprints, forecast). Each runs on its own: if one fails, it is
logged and the cycle carries on. Time and peak memory of every step go into the cycle's timing log.
"""
from __future__ import annotations

import logging
import threading
import time
from contextlib import contextmanager

import psutil

from app.services import presentation_service

logger = logging.getLogger(__name__)


@contextmanager
def measured(name: str, timing: dict):
    """Adds <name> (seconds) and <name>_peak_mb (highest memory of the process while it ran) to `timing`."""
    proc, stop, t = psutil.Process(), threading.Event(), time.perf_counter()
    peak = [proc.memory_info().rss]

    def watch():
        while not stop.wait(0.05):
            peak[0] = max(peak[0], proc.memory_info().rss)
    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        timing[name] = round(time.perf_counter() - t, 3)
        timing[f"{name}_peak_mb"] = round(max(peak[0], proc.memory_info().rss) / 2**20, 1)


def _network(platform, db, day) -> tuple[dict, dict]:
    from app.services import network_service
    out = network_service.run_day(platform, db, day)
    for c in out["top_clusters"]:
        del c["names"]                  # names are stored once, in entity_mentions
    return {"network_proximity": out.pop("proximity")}, out


def _fingerprints(platform, db, day) -> tuple[dict, dict]:
    from app.services import fingerprint_service
    found, summary = fingerprint_service.run_day(platform, db, day)
    return {"fingerprint_match": found}, summary


def _forecast(platform, db, day) -> tuple[dict, dict]:
    from app.services import forecast_service
    prior, summary = forecast_service.run_day(platform, db, day)
    return {"forecast_prior": prior}, summary


STEPS = {"network": _network, "fingerprints": _fingerprints, "forecast": _forecast}


def run_day(platform, day) -> dict:
    from app.db.session import SessionLocal
    out = {"components": {}, "summary": {}, "timing": {}}
    for name, step in STEPS.items():
        db = SessionLocal()
        try:
            with measured(name, out["timing"]):
                components, out["summary"][name] = step(platform, db, day)
            out["components"].update(components)
        except Exception as e:
            db.rollback()
            logger.exception("Daily %s step failed for %s; the cycle carries on", name, day)
            out["summary"][name] = {"error": f"{type(e).__name__}: {e}"}
        finally:
            db.close()
    presentation_service.forget()           # today's disclosures brought new names
    return out
