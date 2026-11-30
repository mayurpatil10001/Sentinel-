"""
Adaptive thresholds and near-misses (build-prompt Phase 6), DB side.

Near-misses from live scans go to `detector_candidates` (never alerts). Proposals, approvals and
rejections are KB events; the active adapted values are derived from those events (and rollbacks) and
pushed into app/detection/threshold_registry.py's resolver — the registry file itself is never edited.
Mode `suggest` (default) waits for a human approval; `auto` applies at once. Every adapted value is still
an UNVALIDATED_HEURISTIC.
"""
from __future__ import annotations

import logging
import random
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Alert, Case, DetectorCandidate, Instrument, KbVersion
from app.detection import threshold_registry as registry
from app.nirikshak_ai import thresholds as th
from app.nirikshak_ai.schema import liquidity_bucket
from app.services import ai_service
from app.services import verdict_service as vs

logger = logging.getLogger(__name__)
PATTERN_OF = {name: pattern for pattern, name in registry.ADAPTABLE.items()}


def cfg() -> dict:
    return vs.config()["thresholds"]


def segment(bucket, instrument_type) -> str:
    return registry.segment_key(bucket, instrument_type)


def segment_of(inst: Instrument) -> str:
    it = getattr(inst.instrument_type, "value", inst.instrument_type)
    return segment(liquidity_bucket(inst.avg_daily_volume_30d), it)


# -- near-misses ----------------------------------------------------------------------------------------
def log_near_misses(db: Session, inst: Instrument, buf: list, source: str) -> int:
    """Store captured near-misses (one per instrument / threshold / day; the first one is kept)."""
    seg = segment_of(inst)
    return _store(db, [{**nm, "symbol": inst.symbol, "segment": seg, "instrument_id": inst.id} for nm in buf], source)


def log_symbol_near_misses(db: Session, buf: list, source: str = "eod") -> int:
    """Near-misses identified by symbol (end-of-day and derivative detectors); the instrument row is linked
    when it exists. Segment: as captured, else from the instrument, else unknown."""
    rows = []
    for nm in buf:
        if not nm.get("symbol"):
            continue
        inst = db.query(Instrument).filter(Instrument.symbol == nm["symbol"], Instrument.exchange == "NSE").first()
        seg = nm.get("segment") or (segment_of(inst) if inst else segment(None, None))
        rows.append({**nm, "segment": seg, "instrument_id": inst.id if inst else None})
    return _store(db, rows, source)


def _store(db: Session, rows: list, source: str) -> int:
    """One near-miss per symbol / threshold / day (the first one is kept)."""
    from app.services import live_guard
    n = 0
    for nm in rows:
        if not live_guard.allowed(nm["symbol"]):     # synthetic / test symbols never reach a live DB
            continue
        exists = db.query(DetectorCandidate.id).filter_by(symbol=nm["symbol"], threshold_name=nm["threshold_name"],
                                                          event_date=nm["event_date"]).first()
        if exists:
            continue
        db.add(DetectorCandidate(symbol=nm["symbol"], instrument_id=nm.get("instrument_id"),
                                 pattern_type=nm["pattern_type"], threshold_name=nm["threshold_name"],
                                 segment=nm["segment"], value=nm["value"], threshold_value=nm["threshold_value"],
                                 event_date=nm["event_date"], evidence=_jsonable(nm.get("evidence", {})),
                                 source=source))
        try:
            db.commit()
            n += 1
        except IntegrityError:
            db.rollback()
    return n


def _jsonable(d: dict) -> dict:
    out = {}
    for k, v in (d or {}).items():
        if hasattr(v, "isoformat"):
            v = v.isoformat()
        elif hasattr(v, "item"):
            v = v.item()
        elif isinstance(v, float) and v != v:
            v = None
        out[k] = v
    return out


def sample_candidates(db: Session, n: int = 20, seed: Optional[int] = None) -> list:
    """A random sample of unreviewed near-misses to review."""
    rows = db.query(DetectorCandidate).filter(DetectorCandidate.review_label.is_(None)).order_by(DetectorCandidate.id).all()
    random.Random(seed).shuffle(rows)
    return rows[:n]


def review_candidate(db: Session, cand_id: str, label: str, reviewer: str, notes: str = "",
                     now: Optional[datetime] = None) -> dict:
    if label not in vs.LABELS:
        raise vs.VerdictError(f"label must be one of {vs.LABELS}")
    if not (reviewer or "").strip():
        raise vs.VerdictError("a reviewer is required")
    c = db.get(DetectorCandidate, cand_id)
    if c is None:
        raise vs.VerdictError(f"near-miss {cand_id} not found")
    if c.review_label is not None:
        raise vs.VerdictError("this near-miss was already reviewed (reviews are not changed)")
    c.review_label, c.reviewer, c.review_notes = label, reviewer.strip(), notes or ""
    c.reviewed_at = now or datetime.utcnow()
    db.commit()
    evaluate(db, c.threshold_name, c.segment, now=now)
    return {"id": c.id, "review_label": c.review_label, "reviewer": c.reviewer}


# -- state ----------------------------------------------------------------------------------------------
def refresh(db: Session) -> dict:
    """Push the active adapted values (from KB events) into the threshold resolver."""
    vals = ai_service.derive(ai_service.events(db))["thresholds"]
    registry.set_adapted(vals)
    return vals


def _thr_events(db: Session) -> list:
    return (db.query(KbVersion).filter(KbVersion.event_type.in_(("threshold_proposed", "threshold_applied",
                                                                   "threshold_rejected")))
            .order_by(KbVersion.version).all())


def pending(db: Session) -> list:
    evs = _thr_events(db)
    closed = {e.payload.get("proposal_version") for e in evs if e.event_type != "threshold_proposed"}
    return [e for e in evs if e.event_type == "threshold_proposed" and e.version not in closed]


def _last_applied(db: Session, name: str, seg: str) -> Optional[KbVersion]:
    rows = [e for e in _thr_events(db) if e.event_type == "threshold_applied"
            and e.payload["threshold_name"] == name and e.payload["segment"] == seg]
    return rows[-1] if rows else None


def current_value(db: Session, name: str, seg: str) -> float:
    return ai_service.derive(ai_service.events(db))["thresholds"].get((name, seg), registry.base(name))


def unit_evidence(db: Session, name: str, seg: str) -> dict:
    """Reviewed alerts and near-misses in the unit since its last applied change."""
    last = _last_applied(db, name, seg)
    since = last.created_at if last else None
    pattern = PATTERN_OF[name]
    conf, fp, vids = 0, 0, []
    for c in db.query(Case).filter(Case.pattern_type == pattern).all():
        ctx = c.context or {}
        if segment(ctx.get("liquidity_bucket"), ctx.get("instrument_type")) != seg or c.label not in vs.TRAINABLE:
            continue
        a = db.get(Alert, c.alert_id)
        if since is not None and a.detected_at is not None and a.detected_at <= since:
            continue
        vids.append(c.verdict_id)
        conf += c.label == "confirmed_manipulation"
        fp += c.label == "false_positive"
    q = db.query(DetectorCandidate).filter(DetectorCandidate.threshold_name == name, DetectorCandidate.segment == seg,
                                           DetectorCandidate.review_label.isnot(None))
    if since is not None:
        q = q.filter(DetectorCandidate.reviewed_at > since)
    nms = [c for c in q.all() if c.review_label in vs.TRAINABLE]
    return {"confirmed": conf, "false_positive": fp, "verdict_ids": vids,
            "nm_reviewed": len(nms), "nm_confirmed": sum(c.review_label == "confirmed_manipulation" for c in nms),
            "candidate_ids": [c.id for c in nms]}


# -- proposals ------------------------------------------------------------------------------------------
def _cooling(db: Session, name: str, seg: str, now: datetime) -> bool:
    last = _last_applied(db, name, seg)
    return last is not None and now - last.created_at < timedelta(days=int(cfg()["cooldown_days"]))


def evaluate(db: Session, name: str, seg: str, now: Optional[datetime] = None) -> Optional[KbVersion]:
    """Write a proposal for the unit if the evidence calls for one (and apply it in auto mode)."""
    now = now or datetime.utcnow()
    eng = ai_service.get_engine(db)
    if eng.frozen_thresholds or name not in PATTERN_OF:
        return None
    if any(p.payload["threshold_name"] == name and p.payload["segment"] == seg for p in pending(db)):
        return None
    if _cooling(db, name, seg, now):
        return None
    ev = unit_evidence(db, name, seg)
    old = current_value(db, name, seg)
    p = th.propose(old, registry.get_entry(name), ev["confirmed"], ev["false_positive"], ev["nm_confirmed"],
                   ev["nm_reviewed"], cfg())
    if p is None:
        return None
    row = ai_service.write_event(db, "threshold_proposed", actor="engine",
                                 payload={"threshold_name": name, "segment": seg, "pattern_type": PATTERN_OF[name],
                                          **p, "mode": cfg()["mode"]},
                                 evidence=ev["verdict_ids"] + ev["candidate_ids"], at=now)
    if cfg()["mode"] == "auto":
        approve(db, row.version, actor="engine", now=now)
    return row


def after_verdict(db: Session, verdict) -> None:
    a = db.get(Alert, verdict.alert_id)
    name = registry.ADAPTABLE.get(a.pattern_type) if a else None
    if name:
        evaluate(db, name, segment_of(db.get(Instrument, a.instrument_id)))


def approve(db: Session, proposal_version: int, actor: str, now: Optional[datetime] = None) -> dict:
    now = now or datetime.utcnow()
    prop = next((p for p in pending(db) if p.version == proposal_version), None)
    if prop is None:
        raise ValueError(f"no pending proposal {proposal_version}")
    if ai_service.get_engine(db).frozen_thresholds:
        raise ValueError("threshold adaptation is frozen")
    p = prop.payload
    name, seg = p["threshold_name"], p["segment"]
    if _cooling(db, name, seg, now):
        raise ValueError(f"{name} @ {seg} changed less than {cfg()['cooldown_days']} days ago")
    old = current_value(db, name, seg)
    if not th.within_limits(old, p["new"], registry.get_entry(name)):
        raise ValueError(f"{p['new']} is outside the limits for {name} (from {old})")
    row = ai_service.write_event(db, "threshold_applied", actor=actor,
                                 payload={"threshold_name": name, "segment": seg, "old": old, "new": p["new"],
                                          "proposal_version": proposal_version, "reason": p["reason"]},
                                 evidence=prop.evidence, at=now)
    refresh(db)
    return {"version": row.version, **row.payload}


def reject(db: Session, proposal_version: int, actor: str, reason: str = "") -> dict:
    prop = next((p for p in pending(db) if p.version == proposal_version), None)
    if prop is None:
        raise ValueError(f"no pending proposal {proposal_version}")
    row = ai_service.write_event(db, "threshold_rejected", actor=actor,
                                 payload={"threshold_name": prop.payload["threshold_name"],
                                          "segment": prop.payload["segment"], "proposal_version": proposal_version,
                                          "reason": reason}, evidence=prop.evidence)
    return {"version": row.version, **row.payload}


def overview(db: Session) -> list:
    """Base vs adapted value per adaptable threshold and segment, with limits."""
    active = ai_service.derive(ai_service.events(db))["thresholds"]
    out = []
    for pattern, name in registry.ADAPTABLE.items():
        e = registry.get_entry(name)
        segs = sorted({s for (n, s) in active if n == name})
        adapted = []
        for s in segs:
            last = _last_applied(db, name, s)
            n_ev = len(last.evidence or []) if last else 0
            adapted.append({"segment": s, "value": active[(name, s)], "evidence_n": n_ev,
                            "basis": f"UNVALIDATED_HEURISTIC (adapted from {n_ev} verdicts)"})
        out.append({"threshold_name": name, "pattern_type": pattern, "base": e["value"], "min": e["min"],
                    "max": e["max"], "max_step_pct": e["max_step_pct"], "adapted": adapted,
                    "basis": "UNVALIDATED_HEURISTIC"})
    return out


def overview_rows(db: Session) -> list:
    """Flat rows for the desktop: one per threshold (base) and per adapted segment."""
    rows = []
    for o in overview(db):
        rows.append({"threshold_name": o["threshold_name"], "pattern_type": o["pattern_type"], "segment": "all (base)",
                     "value": o["base"], "limits": f"{o['min']} – {o['max']}, ≤ {o['max_step_pct']:g} % per change",
                     "basis": o["basis"]})
        for a in o["adapted"]:
            rows.append({"threshold_name": o["threshold_name"], "pattern_type": o["pattern_type"],
                         "segment": a["segment"], "value": a["value"], "limits": "", "basis": a["basis"]})
    return rows


def pending_rows(db: Session) -> list:
    out = []
    for p in pending(db):
        d = p.payload
        out.append({"version": p.version, "threshold_name": d["threshold_name"], "segment": d["segment"],
                    "old": d["old"], "new": d["new"], "direction": d["direction"],
                    "reviewed_alerts": d["reviewed_alerts"], "confirmed": d["confirmed"],
                    "false_positive": d["false_positive"], "near_miss_confirmed": d["near_miss_confirmed"],
                    "precision_upper_90": d["posterior"]["precision_upper_90"], "reason": d["reason"],
                    "evidence_n": len(p.evidence or []), "created_at": p.created_at.isoformat(timespec="seconds")})
    return out


def sample_rows(db: Session, n: int = 20, seed: Optional[int] = None) -> list:
    out = []
    for c in sample_candidates(db, n, seed):
        out.append({"id": c.id, "symbol": c.symbol, "pattern_type": c.pattern_type,
                    "threshold_name": c.threshold_name, "value": c.value, "threshold_value": c.threshold_value,
                    "share_of_threshold": c.value / c.threshold_value if c.threshold_value else None,
                    "segment": c.segment, "event_date": c.event_date.isoformat(), "source": c.source,
                    "evidence": c.evidence})
    return out
