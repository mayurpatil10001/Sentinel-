"""
Emerging patterns (architecture Phase H), service side.

After each daily cycle: today's unexplained anomalies (high L3 anomaly z, no L2 detector — from the briefing)
get their L1 peer-residual vectors from the market store and wait in the current ISO week's buffer; when a
new week starts, the finished week is clustered (app/nirikshak_ai/emerging.py). State lives in the model
store (versioned JSON). Promote / dismiss are human actions, recorded as AI KB events. A promoted pattern
becomes a pattern_type with its own verdict learner: its matches in the daily (EOD) cycle become alerts
(UNVALIDATED_HEURISTIC similarity score) that analysts review in the Review Queue. Live scans are untouched.
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta

import numpy as np

from app.nirikshak_ai.emerging import DIMS, EmergingPatterns

logger = logging.getLogger(__name__)
NAME = "emerging_patterns"


def _cfg() -> dict:
    from app.services.verdict_service import config
    return config().get("emerging", {})


def _week(d: date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def load(platform) -> tuple:
    st = platform.model_store.load(NAME) or {"buffer_week": None, "buffer": [], "last_day": None, "engine": None}
    em = EmergingPatterns(_cfg())
    if st["engine"]:
        em.load_state_dict(st["engine"])
    return st, em


def _save(platform, st: dict, em: EmergingPatterns, meta: dict) -> None:
    st["engine"] = em.state_dict()
    platform.model_store.save(NAME, st, meta=meta)


def _vectors(ms, day: date, symbols: list) -> list:
    if not symbols or day not in set(ms.dates("residuals")):
        return []
    df = ms.read("residuals", day, day, columns=["symbol"] + [d for d in DIMS])
    df = df[df["symbol"].isin(symbols)]
    return [(day.isoformat(), r["symbol"], [None if r[d] != r[d] else float(r[d]) for d in DIMS])
            for r in df.to_dict("records")]


def process_day(platform, day: date, unexplained: list) -> dict:
    """Buffer today's unexplained anomalies; cluster the previous week when a new week starts."""
    st, em = load(platform)
    if st["last_day"] and date.fromisoformat(st["last_day"]) >= day:
        return {"skipped": "day already processed"}
    items = _vectors(platform.market_store, day, unexplained)
    events = []
    wk = _week(day)
    if st["buffer_week"] and st["buffer_week"] != wk:
        events = em.add_week(st["buffer_week"], st["buffer"])
        st["buffer"] = []
    st["buffer_week"] = wk
    st["buffer"] = st["buffer"] + items
    st["last_day"] = day.isoformat()
    matches = []
    for d_iso, sym, vec in items:
        hit = em.nearest(vec, ("promoted",))
        if hit:
            matches.append({"day": d_iso, "symbol": sym, "pattern_type": pattern_type(hit[0]["name"]),
                            "cluster": hit[0]["id"], "distance": hit[1], "radius": em.radius})
    _save(platform, st, em, {"day": day.isoformat(), "events": len(events)})
    return {"buffered": len(items), "candidates": events, "matches": matches}


def pattern_type(name: str) -> str:
    return "emerging_" + re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")


def rows(platform) -> list:
    _, em = load(platform)
    return [{"id": c["id"], "status": c["status"], "name": c["name"] or "", "weeks": len(c["weeks"]),
             "members": c["n"], "first_week": c["weeks"][0] if c["weeks"] else "", "profile": em.profile(c),
             "recent_members": c["members"][-10:]} for c in em.clusters if c["status"] != "dismissed"]


def promote(platform, db, cid: int, name: str, actor: str) -> dict:
    if not (name or "").strip():
        raise ValueError("a name is required")
    st, em = load(platform)
    c = em.promote(cid, name.strip())
    from app.services import ai_service
    ai_service.write_event(db, "pattern_promoted", actor=actor,
                           payload={"cluster": cid, "name": c["name"], "pattern_type": pattern_type(c["name"]),
                                    "profile": em.profile(c), "members": c["n"], "weeks": list(c["weeks"])})
    _save(platform, st, em, {"promoted": cid})
    return {"cluster": cid, "pattern_type": pattern_type(c["name"])}


def dismiss(platform, db, cid: int, actor: str) -> dict:
    st, em = load(platform)
    em.dismiss(cid)
    from app.services import ai_service
    ai_service.write_event(db, "pattern_dismissed", actor=actor, payload={"cluster": cid})
    _save(platform, st, em, {"dismissed": cid})
    return {"cluster": cid}


def alert_matches(db, matches: list) -> int:
    """Promoted-pattern matches → alerts (EOD only). Score = 0.45 + 0.5 × (1 − distance / radius), a heuristic."""
    from app.alerts.manager import create_or_update_alert
    from app.db.models import Instrument, InstrumentType
    from app.services import live_guard
    n = 0
    for m in matches:
        if not live_guard.allowed(m["symbol"]):
            continue
        inst = db.query(Instrument).filter(Instrument.symbol == m["symbol"], Instrument.exchange == "NSE").first()
        if inst is None:     # EOD-only scrip with no instrument row yet (additive, nothing is overwritten)
            inst = Instrument(symbol=m["symbol"], exchange="NSE", instrument_type=InstrumentType.EQUITY,
                              source="eod_history")
            db.add(inst)
            db.commit()
        score = float(np.clip(0.45 + 0.5 * (1 - m["distance"] / m["radius"]), 0.45, 0.95))
        d = date.fromisoformat(m["day"])
        start = datetime(d.year, d.month, d.day, 3, 45)
        a, action = create_or_update_alert(
            db, inst, m["pattern_type"], score, "high" if score >= 0.6 else "medium", [], start,
            start + timedelta(hours=6),
            f"[EMERGING PATTERN | UNVALIDATED_HEURISTIC] {m['symbol']} on {d}: its L1 peer-residual profile is "
            f"close to the analyst-promoted emerging pattern {m['pattern_type']} (distance {m['distance']:.2f}, "
            f"radius {m['radius']:.2f}). No rule detector fired. This is a statistical similarity, NOT a finding "
            f"of manipulation.", event_date=d, source="eod_history")
        n += action == "created"
    return n


def after_cycle(platform, day: date, brief: dict) -> dict:
    """Daily hook. Never fails the cycle."""
    try:
        res = process_day(platform, day, brief.get("unexplained", []))
        if res.get("matches"):
            from app.db.session import SessionLocal
            db = SessionLocal()
            try:
                res["alerts_created"] = alert_matches(db, res["matches"])
            finally:
                db.close()
        return res
    except Exception as e:
        logger.warning("Emerging-pattern step skipped for %s: %s", day, e)
        return {"error": str(e)}
