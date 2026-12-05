"""
Verdicts (build-prompt Phase 3): the append-only label log the AI learns from — analysts and SEBI orders
only, never the engine's own outputs.

  effective verdict   the latest non-superseded verdict; a sebi_order verdict overrides analyst ones
  trainable           confirmed_manipulation / false_positive (inconclusive is stored, never trained on)
  weights             config/nirikshak_ai.yaml; per-reviewer cap: no reviewer above 60 % of a pattern's weight
"""
from __future__ import annotations

import csv
import logging
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Optional

import yaml
from sqlalchemy.orm import Session

from app.db.models import Alert, AlertFeatures, AlertStatusEvent, Case, Instrument, Verdict

logger = logging.getLogger(__name__)
LABELS = ("confirmed_manipulation", "false_positive", "inconclusive")
TRAINABLE = ("confirmed_manipulation", "false_positive")
SOURCES = ("analyst", "sebi_order")
_CONFIG = Path(__file__).resolve().parents[2] / "config" / "nirikshak_ai.yaml"


def config() -> dict:
    return yaml.safe_load(_CONFIG.read_text(encoding="utf-8")) or {}


class VerdictError(ValueError):
    pass


def record_verdict(db: Session, alert_id: str, label: str, source: str, reviewer: str, *, notes: str = "",
                   order_type: Optional[str] = None, sebi_order_ref=None, sebi_order_date=None, sebi_order_url=None,
                   supersedes_verdict_id: Optional[str] = None, weight: Optional[float] = None,
                   rebuild: bool = True, learn: bool = True) -> Verdict:
    if label not in LABELS:
        raise VerdictError(f"label must be one of {LABELS}")
    if source not in SOURCES:
        raise VerdictError(f"source must be one of {SOURCES}")
    if not (reviewer or "").strip():
        raise VerdictError("a reviewer is required")
    if db.get(Alert, alert_id) is None:
        raise VerdictError(f"alert {alert_id} not found")
    if supersedes_verdict_id is not None:
        old = db.get(Verdict, supersedes_verdict_id)
        if old is None or old.alert_id != alert_id:
            raise VerdictError("supersedes_verdict_id must be a verdict of the same alert")
    w = config()["verdict_weights"]
    if weight is None:
        weight = (w["analyst"] if source == "analyst"
                  else w["sebi_interim"] if order_type == "interim" else w["sebi_final"])
    v = Verdict(alert_id=alert_id, label=label, source=source, reviewer=reviewer.strip(), weight=float(weight),
                sebi_order_ref=sebi_order_ref, sebi_order_date=sebi_order_date, sebi_order_url=sebi_order_url,
                notes=notes or "", supersedes_verdict_id=supersedes_verdict_id)
    db.add(v)
    db.commit()
    if rebuild:
        rebuild_case(db, alert_id)
    if learn:     # the verdict is already safely stored; a learning failure must not lose it
        try:
            from app.services import ai_service
            ai_service.learn_from_verdict(db, v.id)
        except Exception as e:
            db.rollback()
            logger.warning("Learning from verdict %s failed (stored; will be learned at next start): %s", v.id, e)
    return v


def pick_effective(rows):
    """rows in log order → the effective one: latest non-superseded, sebi_order overriding analyst."""
    superseded = {r.supersedes_verdict_id for r in rows if r.supersedes_verdict_id}
    live = [r for r in rows if r.id not in superseded]
    sebi = [r for r in live if r.source == "sebi_order"]
    pool = sebi or live
    return pool[-1] if pool else None


def effective_verdict(db: Session, alert_id: str) -> Optional[Verdict]:
    return pick_effective(db.query(Verdict).filter_by(alert_id=alert_id).order_by(Verdict.created_at, Verdict.id).all())


def rebuild_case(db: Session, alert_id: str) -> Optional[Case]:
    v = effective_verdict(db, alert_id)
    row = db.get(Case, alert_id)
    alert = db.get(Alert, alert_id)
    snap = db.query(AlertFeatures).filter_by(alert_id=alert_id).first()
    if v is None or alert is None:
        if row is not None:
            db.delete(row)                       # derived table: no effective verdict → no case
            db.commit()
        return None
    data = dict(features=snap.features if snap else [], feature_names=snap.feature_names if snap else [],
                context=snap.context if snap else {}, label=v.label, weight=v.weight,
                pattern_type=alert.pattern_type, instrument_id=alert.instrument_id, event_date=alert.event_date,
                verdict_id=v.id)
    if row is None:
        row = Case(alert_id=alert_id, **data)
        db.add(row)
    else:
        for k, val in data.items():
            setattr(row, k, val)
    db.commit()
    return row


def rebuild_cases(db: Session) -> int:
    """Rebuild the derived `cases` table from the verdict log (cases are never edited by hand)."""
    ids = [r[0] for r in db.query(Verdict.alert_id).distinct()]
    db.query(Case).delete()
    db.commit()
    return sum(rebuild_case(db, a) is not None for a in ids)


def training_weights(cases: list[dict], cap: Optional[float] = None) -> list[float]:
    """
    Per-reviewer influence cap: within each pattern_type no reviewer may hold more than `cap` of the total
    trainable weight; the over-share reviewer's weights are scaled down (only possible when others exist).
    cases: dicts with pattern_type, reviewer, weight, label.
    """
    cap = config()["reviewer_cap"] if cap is None else cap
    out = [c["weight"] if c["label"] in TRAINABLE else 0.0 for c in cases]
    by_pattern = defaultdict(list)
    for i, c in enumerate(cases):
        if c["label"] in TRAINABLE:
            by_pattern[c["pattern_type"]].append(i)
    for idx in by_pattern.values():
        per = defaultdict(float)
        for i in idx:
            per[cases[i]["reviewer"]] += out[i]
        total = sum(per.values())
        for r, wr in per.items():
            others = total - wr
            if total > 0 and wr / total > cap and others > 0:
                f = cap * others / ((1 - cap) * wr)
                for i in idx:
                    if cases[i]["reviewer"] == r:
                        out[i] *= f
    return out


def import_sebi_orders(db: Session, csv_path: str, dry_run: bool = False) -> dict:
    """
    CSV: order_ref, order_date, order_url, order_type(final|interim), symbol, exchange, period_start,
    period_end, pattern_type, outcome(confirmed|dismissed). Matches alerts of that symbol whose event_date
    falls in the period and whose pattern_type matches; writes one sebi_order verdict per match.
    Unmatched rows are reported, never invented. dry_run=True only previews.
    """
    with open(csv_path, newline="", encoding="utf-8") as f:
        return import_sebi_rows(db, csv.DictReader(f), dry_run)


def import_sebi_rows(db: Session, rows, dry_run: bool = False, notes: str = "imported from SEBI order CSV") -> dict:
    matched, unmatched = [], []
    for row in rows:
        try:
            lo, hi = date.fromisoformat(row["period_start"]), date.fromisoformat(row["period_end"])
            label = {"confirmed": "confirmed_manipulation", "dismissed": "false_positive"}[row["outcome"].strip()]
        except (KeyError, ValueError) as e:
            unmatched.append({**row, "reason": f"invalid row: {e}"})
            continue
        alerts = (db.query(Alert).join(Instrument, Alert.instrument_id == Instrument.id)
                  .filter(Instrument.symbol == row["symbol"].strip(), Instrument.exchange == row["exchange"].strip(),
                          Alert.pattern_type == row["pattern_type"].strip(),
                          Alert.event_date >= lo, Alert.event_date <= hi).all())
        if not alerts:
            unmatched.append({**row, "reason": "no alert of that symbol / pattern in the period"})
            continue
        for a in alerts:
            matched.append({"order_ref": row["order_ref"], "alert_id": a.id, "event_date": a.event_date.isoformat(),
                            "label": label})
            if not dry_run:
                record_verdict(db, a.id, label, "sebi_order", reviewer=f"SEBI order {row['order_ref']}",
                               order_type=row.get("order_type", "final").strip(), sebi_order_ref=row["order_ref"],
                               sebi_order_date=date.fromisoformat(row["order_date"]),
                               sebi_order_url=row.get("order_url"), notes=notes)
    return {"matched": matched, "unmatched": unmatched, "dry_run": dry_run}


STATUS_NOTE = "from alert status event "


def verdict_from_status_event(db: Session, ev, learn: bool = True) -> Verdict:
    return record_verdict(db, ev.alert_id, ev.outcome, "analyst", reviewer=ev.actor or "analyst",
                          notes=f"{STATUS_NOTE}{ev.id}: {ev.reason}"[:4096], learn=learn)


def migrate_status_outcomes(db: Session) -> int:
    """Each closed alert's outcome (alert_status_events) → an analyst verdict, once. Idempotent."""
    done = {n.split(STATUS_NOTE, 1)[1].split(":", 1)[0] for (n,) in db.query(Verdict.notes)
            if n and n.startswith(STATUS_NOTE)}
    n = 0
    # only analysts' closing transitions: a system "scope" closure (ETF / non-equity) is never a verdict
    for ev in (db.query(AlertStatusEvent).filter(AlertStatusEvent.to_status == "closed", AlertStatusEvent.kind == "transition",
                                                 AlertStatusEvent.outcome.isnot(None))
               .order_by(AlertStatusEvent.created_at).all()):
        if ev.id in done or ev.outcome not in LABELS:
            continue
        verdict_from_status_event(db, ev, learn=False)
        n += 1
    if n:
        logger.info("Turned %d closed-alert outcome(s) into analyst verdicts.", n)
    return n


def bootstrap(db: Session) -> int:
    """
    Startup: existing closed-alert outcomes become verdicts so learning starts from what is there, then the
    AI learns any verdict not learned yet (in log order) and scores open alerts. Never blocks startup.
    """
    try:
        n = migrate_status_outcomes(db)
        from app.services import ai_service, threshold_service
        ai_service.catch_up(db)
        threshold_service.refresh(db)
        return n
    except Exception as e:
        db.rollback()
        logger.warning("Verdict bootstrap failed: %s", e)
        return 0
