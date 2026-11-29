"""
Nirikshak AI service (build-prompt Phases 5-6): the DB side of the verdict-learning engine.

Event sourcing: every change to the AI's knowledge is a row in `kb_versions` (never edited). The engine
state at version V = replay, from empty, of the effective learned verdicts (in the order they were learned)
and the weak labels, as left by the events up to V (a rollback event resets the learned set to that of an
earlier version). Incremental learning gives exactly the same state as that replay; a correction of an
already-learned alert triggers a full rebuild so it stays that way. Labels come only from verdicts and,
for the separate weak-label head, from public exchange lists — never from the engine's own outputs.
"""
from __future__ import annotations

import logging
import threading
from datetime import date, datetime, timedelta
from typing import Optional

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import Alert, AlertFeatures, Instrument, KbVersion, Verdict
from app.nirikshak_ai.engine import NirikshakEngine
from app.nirikshak_ai.schema import SCHEMA_VERSION, is_demo_source, upgrade
from app.services import verdict_service as vs

logger = logging.getLogger(__name__)
_engines: dict = {}
_lock = threading.RLock()
LEARN_EVENTS = ("verdict_learned", "weak_label_learned")


# -- KB event log ---------------------------------------------------------------------------------------
def current_version(db: Session) -> int:
    return db.query(func.max(KbVersion.version)).scalar() or 0


def write_event(db: Session, event_type: str, actor: str = "engine", payload=None, evidence=None,
                metrics_before=None, metrics_after=None) -> KbVersion:
    for _ in range(5):
        row = KbVersion(version=current_version(db) + 1, event_type=event_type, actor=actor, payload=payload or {},
                        evidence=evidence or [], metrics_before=metrics_before, metrics_after=metrics_after)
        db.add(row)
        try:
            db.commit()
            return row
        except IntegrityError:        # another process took this version number
            db.rollback()
    raise RuntimeError("could not allocate a KB version")


def events(db: Session, up_to: Optional[int] = None) -> list:
    q = db.query(KbVersion).order_by(KbVersion.version)
    if up_to is not None:
        q = q.filter(KbVersion.version <= up_to)
    return q.all()


def derive(evs: list) -> dict:
    """
    Walk the event log: the learned items [(version, kind, data)], frozen flag, and the threshold events
    (Phase 6). rollback(to_version) resets the learned items to those at that version.
    """
    targets = {e.payload.get("to_version") for e in evs if e.event_type == "rollback"}
    items, at, frozen = [], {0: []}, False
    for e in evs:
        if e.event_type == "verdict_learned":
            items.append((e.version, "verdict", e.evidence[0]))
        elif e.event_type == "weak_label_learned":
            items.extend((e.version, "weak", lab) for lab in e.payload["labels"])
        elif e.event_type == "rollback":
            v = e.payload["to_version"]
            items = list(at.get(v, []))
        elif e.event_type == "freeze":
            frozen = True
        elif e.event_type == "unfreeze":
            frozen = False
        if e.version in targets:
            at[e.version] = list(items)
    return {"items": items, "frozen": frozen}


# -- records --------------------------------------------------------------------------------------------
def _features(db: Session, alert: Alert) -> list:
    snap = db.query(AlertFeatures).filter_by(alert_id=alert.id).first()
    if snap is None:      # alert from before Phase 3: snapshot now from data before its event date (no look-ahead)
        from app.services.ai_snapshot import snapshot_alert
        snap = snapshot_alert(db, alert, db.get(Instrument, alert.instrument_id))
        snap.context = {**snap.context, "backfilled": True}
        db.commit()
    vals = upgrade(snap.feature_names, snap.features, SCHEMA_VERSION)
    return [None if v != v else float(v) for v in vals]


def _record(db: Session, v: Verdict) -> dict:
    a = db.get(Alert, v.alert_id)
    return {"verdict_id": v.id, "alert_id": a.id, "label": v.label, "weight": v.weight, "reviewer": v.reviewer,
            "pattern_type": a.pattern_type, "features": _features(db, a), "is_demo": is_demo_source(a.source)}


def _effective_sequence(db: Session, items: list) -> list:
    """Learned items → what to replay: each alert's effective learned verdict at its learned position, weak labels."""
    vids = [d for _, k, d in items if k == "verdict"]
    rows = {r.id: r for r in db.query(Verdict).filter(Verdict.id.in_(vids)).all()} if vids else {}
    by_alert: dict = {}
    for vid in vids:
        by_alert.setdefault(rows[vid].alert_id, []).append(rows[vid])
    eff = {aid: vs.pick_effective(sorted(rs, key=lambda r: (r.created_at, r.id))) for aid, rs in by_alert.items()}
    pos = {e.id: None for e in eff.values() if e is not None}
    seq = []
    for _, kind, data in items:
        if kind == "verdict" and data in pos:
            seq.append(("verdict", rows[data]))
        elif kind == "weak":
            seq.append(("weak", data))
    return seq


# -- engine lifecycle -----------------------------------------------------------------------------------
def _new_engine() -> NirikshakEngine:
    return NirikshakEngine(vs.config())


def rebuild(db: Session, up_to_version: Optional[int] = None) -> NirikshakEngine:
    """Replay the knowledge from empty state (deterministic: same log → same state)."""
    evs = events(db, up_to_version)
    st = derive(evs)
    eng = _new_engine()
    for kind, data in _effective_sequence(db, st["items"]):
        if kind == "verdict":
            eng.learn(_record(db, data))
        else:
            a = db.get(Alert, data["alert_id"])
            if a is not None:
                eng.learn_weak({"features": _features(db, a), "pattern_type": a.pattern_type, "y": data["y"],
                                "weight": data["weight"]})
    eng.kb_version = evs[-1].version if evs else 0
    eng.frozen = st["frozen"]
    return eng


def get_engine(db: Session) -> NirikshakEngine:
    """The process engine for this database, synced to the latest KB version (another process may have learned)."""
    key = id(db.get_bind())
    with _lock:
        eng = _engines.get(key)
        if eng is None or eng.kb_version != current_version(db):
            eng = _engines[key] = rebuild(db)
        return eng


def _set_engine(db: Session, eng: NirikshakEngine) -> None:
    with _lock:
        _engines[id(db.get_bind())] = eng


def reset_cache() -> None:
    with _lock:
        _engines.clear()


# -- learning -------------------------------------------------------------------------------------------
def learn_from_verdict(db: Session, verdict_id: str, rescore: bool = True) -> dict:
    try:
        return _learn(db, verdict_id, rescore)
    except Exception:
        reset_cache()            # in-memory state may be ahead of the KB log: rebuild on next use
        raise


def _learn(db: Session, verdict_id: str, rescore: bool) -> dict:
    with _lock:
        eng = get_engine(db)
        if getattr(eng, "frozen", False):
            return {"learned": False, "reason": "knowledge base frozen: verdict recorded, not learned"}
        v = db.get(Verdict, verdict_id)
        if v is None:
            raise vs.VerdictError(f"verdict {verdict_id} not found")
        st = derive(events(db))
        learned = [d for _, k, d in st["items"] if k == "verdict"]
        if verdict_id in learned:
            return {"learned": False, "reason": "already learned"}
        same = [r for r in db.query(Verdict).filter(Verdict.alert_id == v.alert_id).all() if r.id in learned]
        order = lambda rs: sorted(rs, key=lambda r: (r.created_at, r.id))
        prior = vs.pick_effective(order(same))
        new = vs.pick_effective(order(same + [v]))
        a = db.get(Alert, v.alert_id)
        before = eng.models.bundles.get(a.pattern_type)
        mb = before.metrics.rolling() if before else None
        out = {"events": []}
        if prior is None:
            out = eng.learn(_record(db, v))
        elif new.id != prior.id:
            out = None                       # correction of a learned alert: rebuild after the event is written
        payload = {"alert_id": v.alert_id, "label": v.label, "source": v.source, "pattern_type": a.pattern_type,
                   "effective": new.id == v.id, "rebuilt": out is None}
        if out is None:
            ev = write_event(db, "verdict_learned", actor=v.reviewer, payload=payload, evidence=[v.id], metrics_before=mb)
            eng = rebuild(db)
            _set_engine(db, eng)
        else:
            after = eng.models.bundles.get(a.pattern_type)
            ev = write_event(db, "verdict_learned", actor=v.reviewer, payload=payload, evidence=[v.id],
                             metrics_before=mb, metrics_after=after.metrics.rolling() if after else None)
            for e in out["events"]:
                write_event(db, e["event_type"], payload=e, evidence=[v.id])
            eng.kb_version = current_version(db)
        if rescore:
            rescore_open(db)
        return {"learned": True, "kb_version": eng.kb_version, "drift": [e for e in (out or {}).get("events", [])],
                "version": ev.version}


def catch_up(db: Session) -> int:
    """Learn every verdict not learned yet, in log order (startup; also after unfreeze)."""
    eng = get_engine(db)
    if getattr(eng, "frozen", False):
        return 0
    learned = {d for _, k, d in derive(events(db))["items"] if k == "verdict"}
    todo = [v.id for v in db.query(Verdict).order_by(Verdict.created_at, Verdict.id).all() if v.id not in learned]
    for vid in todo:
        learn_from_verdict(db, vid, rescore=False)
    rescore_open(db)
    return len(todo)


# -- scoring --------------------------------------------------------------------------------------------
def assess(db: Session, alert_id: str) -> dict:
    a = db.get(Alert, alert_id)
    if a is None:
        raise vs.VerdictError(f"alert {alert_id} not found")
    return get_engine(db).score(_features(db, a), a.pattern_type, alert_id=a.id)


def score_alert(db: Session, alert_id: str) -> dict:
    """Score one alert and store the AI columns on it."""
    res = assess(db, alert_id)
    a = db.get(Alert, alert_id)
    a.ai_probability = res["probability"]
    a.ai_status = res["status"]
    a.ai_kb_version = res["kb_version"]
    a.ai_explanation = res["explanation"][:4096]
    a.ai_scored_at = datetime.utcnow()
    db.commit()
    return res


def rescore_open(db: Session) -> int:
    """Rescore open alerts whose stored assessment is from another KB version."""
    v = get_engine(db).kb_version
    ids = [a.id for a in db.query(Alert).filter(Alert.status != "closed").all() if a.ai_kb_version != v or a.ai_status is None]
    for i in ids:
        score_alert(db, i)
    return len(ids)


def status(db: Session) -> dict:
    eng = get_engine(db)
    st = eng.status()
    st["frozen"] = bool(getattr(eng, "frozen", False))
    st["verdicts_recorded"] = db.query(Verdict).count()
    return st


# -- weak-label head ------------------------------------------------------------------------------------
def _weak_y(ms, symbol: str, lo: date, hi: date) -> Optional[int]:
    """1 if the scrip entered ASM/GSM or had a price-band cut in (lo, hi]; 0 if lists were seen and it didn't;
    None when the window has no list snapshots (unknown is not negative)."""
    seen = False
    for ds in ("asm", "gsm"):
        days = [d for d in ms.dates(ds) if lo < d <= hi]
        if not days:
            continue
        seen = True
        df = ms.read(ds, days[0], days[-1], columns=["symbol"])
        if (df["symbol"] == symbol).any():
            return 1
    days = [d for d in ms.dates("price_bands") if lo < d <= hi]
    if days:
        df = ms.read("price_bands", days[0], days[-1], columns=["symbol", "band_from_pct", "band_to_pct"])
        r = df[df["symbol"] == symbol]
        if ((r["band_to_pct"] < r["band_from_pct"])).any():
            return 1
    return 0 if seen else None


def learn_weak_labels(db: Session, as_of: date, platform=None) -> int:
    """Alerts whose weak-label horizon has passed get a public weak label (one KB event per batch)."""
    eng = get_engine(db)
    if getattr(eng, "frozen", False):
        return 0
    cfg = vs.config()["weak_labels"]
    h = timedelta(days=int(cfg["horizon_days"]))
    if platform is None:
        from app.platform.profile import get_platform
        platform = get_platform()
    ms = platform.market_store
    done = {d["alert_id"] for _, k, d in derive(events(db))["items"] if k == "weak"}
    labels = []
    for a in db.query(Alert).filter(Alert.event_date.isnot(None), Alert.event_date <= as_of - h).order_by(Alert.event_date, Alert.id):
        if a.id in done:
            continue
        sym = db.get(Instrument, a.instrument_id).symbol
        y = _weak_y(ms, sym, a.event_date, a.event_date + h)
        if y is not None:
            labels.append({"alert_id": a.id, "y": y, "weight": float(cfg["weight"])})
    if not labels:
        return 0
    for lab in labels:
        a = db.get(Alert, lab["alert_id"])
        eng.learn_weak({"features": _features(db, a), "pattern_type": a.pattern_type, "y": lab["y"], "weight": lab["weight"]})
    write_event(db, "weak_label_learned", payload={"labels": labels, "as_of": as_of.isoformat(),
                                                   "source": "ASM/GSM lists, price-band cuts"})
    eng.kb_version = current_version(db)
    return len(labels)
