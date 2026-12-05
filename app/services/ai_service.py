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

from app.db.models import Alert, AlertFeatures, Instrument, KbSnapshot, KbVersion, Verdict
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


NON_STATE = ("fingerprint_weights", "pattern_promoted", "pattern_dismissed", "threshold_proposed", "threshold_applied", "threshold_rejected", "drift_detected", "freeze", "unfreeze")


def write_event(db: Session, event_type: str, actor: str = "engine", payload=None, evidence=None,
                metrics_before=None, metrics_after=None, at: Optional[datetime] = None) -> KbVersion:
    for _ in range(5):
        row = KbVersion(version=current_version(db) + 1, event_type=event_type, actor=actor, payload=payload or {},
                        evidence=evidence or [], metrics_before=metrics_before, metrics_after=metrics_after,
                        created_at=at or datetime.utcnow())
        db.add(row)
        try:
            db.commit()
        except IntegrityError:        # another process took this version number
            db.rollback()
            continue
        _follow(db, row)
        return row
    raise RuntimeError("could not allocate a KB version")


def _follow(db: Session, row: KbVersion) -> None:
    """An event that doesn't change learned state: the cached engine just moves to its version."""
    if row.event_type not in NON_STATE:
        return
    with _lock:
        eng = _engines.get(id(db.get_bind()))
        if eng is None or eng.kb_version != row.version - 1:
            return
        if row.event_type in ("freeze", "unfreeze"):
            scope = (row.payload or {}).get("scope", "all")
            if scope in ("all", "learning"):
                eng.frozen = row.event_type == "freeze"
            if scope in ("all", "thresholds"):
                eng.frozen_thresholds = row.event_type == "freeze"
        eng.kb_version = row.version


def events(db: Session, up_to: Optional[int] = None) -> list:
    q = db.query(KbVersion).order_by(KbVersion.version)
    if up_to is not None:
        q = q.filter(KbVersion.version <= up_to)
    return q.all()


def derive(evs: list) -> dict:
    """
    Walk the event log in order:
      items       learned [(version, kind, data)] — verdict ids and weak labels
      thresholds  active adapted values {(name, segment): value} from threshold_applied
      frozen      {"learning": bool, "thresholds": bool} from freeze / unfreeze (payload scope)
    rollback(to_version, scope) resets items (scope learners|all) and thresholds (scope all) to version V.
    """
    targets = {e.payload.get("to_version") for e in evs if e.event_type == "rollback"}
    items, thr, at = [], {}, {0: ([], {})}
    frozen = {"learning": False, "thresholds": False}
    for e in evs:
        t, p = e.event_type, e.payload or {}
        if t == "verdict_learned":
            items.append((e.version, "verdict", e.evidence[0]))
        elif t == "weak_label_learned":
            items.extend((e.version, "weak", lab) for lab in p["labels"])
        elif t == "threshold_applied":
            thr[(p["threshold_name"], p["segment"])] = p["new"]
        elif t == "rollback":
            old_items, old_thr = at.get(p["to_version"], ([], {}))
            items = list(old_items)
            if p.get("scope", "all") == "all":
                thr = dict(old_thr)
        elif t in ("freeze", "unfreeze"):
            for k in (("learning", "thresholds") if p.get("scope", "all") == "all" else (p["scope"],)):
                frozen[k] = t == "freeze"
        if e.version in targets:
            at[e.version] = (list(items), dict(thr))
    return {"items": items, "thresholds": thr, "frozen": frozen}


def ever_learned(evs: list) -> set:
    """Verdicts that had a verdict_learned event at any time (a rollback drops them; they are not re-learned)."""
    return {e.evidence[0] for e in evs if e.event_type == "verdict_learned"}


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
    y, w, _ = v.created_at.isocalendar()
    return {"verdict_id": v.id, "alert_id": a.id, "label": v.label, "weight": v.weight, "reviewer": v.reviewer,
            "pattern_type": a.pattern_type, "features": _features(db, a), "is_demo": is_demo_source(a.source),
            "week": f"{y}-W{w:02d}"}


def _effective_sequence(db: Session, items: list) -> list:
    """Learned items → what to replay, as (version, kind, data): each alert's effective learned verdict at its
    learned position, and the weak labels."""
    vids = [d for _, k, d in items if k == "verdict"]
    rows = {r.id: r for r in db.query(Verdict).filter(Verdict.id.in_(vids)).all()} if vids else {}
    by_alert: dict = {}
    for vid in vids:
        by_alert.setdefault(rows[vid].alert_id, []).append(rows[vid])
    eff = {e.id for e in (vs.pick_effective(sorted(rs, key=lambda r: (r.created_at, r.id)))
                          for rs in by_alert.values()) if e is not None}
    seq = []
    for ver, kind, data in items:
        if kind == "verdict" and data in eff:
            seq.append((ver, "verdict", rows[data]))
        elif kind == "weak":
            seq.append((ver, "weak", data))
    return seq


# -- engine lifecycle -----------------------------------------------------------------------------------
def _new_engine() -> NirikshakEngine:
    return NirikshakEngine(vs.config())


def _usable_snapshot(db: Session, evs: list):
    """Latest snapshot S such that every event after S only appended (no rollback, no correction rebuild)."""
    last = len(evs)
    for i in range(len(evs) - 1, -1, -1):
        e = evs[i]
        if e.event_type == "rollback" or (e.event_type == "verdict_learned" and (e.payload or {}).get("rebuilt")):
            break
        last = i
    floor = evs[last - 1].version if last > 0 else 0       # snapshots at or after this version are usable
    up_to = evs[-1].version if evs else 0
    snap = (db.query(KbSnapshot).filter(KbSnapshot.version >= floor, KbSnapshot.version <= up_to)
            .order_by(KbSnapshot.version.desc()).first())
    if snap is not None and snap.state.get("schema_version") != SCHEMA_VERSION:
        return None                    # a snapshot of another feature schema: replay from empty instead
    return snap


def rebuild(db: Session, up_to_version: Optional[int] = None, use_snapshots: bool = True) -> NirikshakEngine:
    """Replay the knowledge from empty state (deterministic: same log → same state). Snapshots only shortcut it."""
    evs = events(db, up_to_version)
    st = derive(evs)
    eng = _new_engine()
    start = 0
    snap = _usable_snapshot(db, evs) if use_snapshots and evs else None
    if snap is not None:
        eng.load_state_dict(snap.state)
        start = snap.version
    for ver, kind, data in _effective_sequence(db, st["items"]):
        if ver <= start:
            continue
        if kind == "verdict":
            eng.learn(_record(db, data), version=ver)
        else:
            a = db.get(Alert, data["alert_id"])
            if a is not None:
                eng.learn_weak({"features": _features(db, a), "pattern_type": a.pattern_type, "y": data["y"],
                                "weight": data["weight"]})
    eng.kb_version = evs[-1].version if evs else 0
    eng.frozen = st["frozen"]["learning"]
    eng.frozen_thresholds = st["frozen"]["thresholds"]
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


def _maybe_snapshot(db: Session, eng: NirikshakEngine) -> None:
    every = int(vs.config().get("snapshot_every", 50))
    if eng.kb_version and eng.kb_version % every == 0 and db.get(KbSnapshot, eng.kb_version) is None:
        db.add(KbSnapshot(version=eng.kb_version, state=eng.state_dict()))
        db.commit()


def _advance(db: Session, eng: NirikshakEngine) -> None:
    """The in-memory engine now matches the log: record its version, snapshot when due."""
    eng.kb_version = current_version(db)
    _maybe_snapshot(db, eng)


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
        if eng.frozen:
            return {"learned": False, "reason": "knowledge base frozen: verdict recorded, not learned"}
        v = db.get(Verdict, verdict_id)
        if v is None:
            raise vs.VerdictError(f"verdict {verdict_id} not found")
        evs = events(db)
        if verdict_id in ever_learned(evs):
            return {"learned": False, "reason": "already learned"}
        learned = {d for _, k, d in derive(evs)["items"] if k == "verdict"}
        same = [r for r in db.query(Verdict).filter(Verdict.alert_id == v.alert_id).all() if r.id in learned]
        order = lambda rs: sorted(rs, key=lambda r: (r.created_at, r.id))
        prior = vs.pick_effective(order(same))
        new = vs.pick_effective(order(same + [v]))
        a = db.get(Alert, v.alert_id)
        before = eng.models.bundles.get(a.pattern_type)
        mb = before.metrics.rolling() if before else None
        version = current_version(db) + 1          # the version this verdict_learned event will get
        out = {"events": []}
        if prior is None:
            out = eng.learn(_record(db, v), version=version)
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
            if ev.version != version:        # another process wrote in between: replay to stay exact
                eng = rebuild(db)
                _set_engine(db, eng)
            for e in out["events"]:
                write_event(db, e["event_type"], payload=e, evidence=[v.id])
            _advance(db, eng)
        safety = _safety_check(db, eng)
        if safety is None and out is not None:
            from app.services import threshold_service
            threshold_service.after_verdict(db, v)
        if rescore:
            rescore_open(db)
        return {"learned": True, "kb_version": get_engine(db).kb_version, "version": ev.version,
                "drift": list((out or {}).get("events", [])), "safety_rollback": safety}


def _safety_check(db: Session, eng: NirikshakEngine):
    """Automatic safety rollback (Phase 6): learners back to the version 50 updates earlier, thresholds frozen."""
    sc = vs.config().get("safety", {})
    hit = eng.safety_target(int(sc.get("window", 50)), float(sc.get("worsen_pct", 25)))
    if hit is None:
        return None
    reason = (f"automatic safety rollback: rolling log-loss over the last {sc.get('window', 50)} verdicts "
              f"{hit['log_loss_now']:.3f} is more than {sc.get('worsen_pct', 25)} % worse than "
              f"{hit['log_loss_then']:.3f} at version {hit['to_version']}")
    rollback(db, hit["to_version"], actor="engine", scope="learners", reason=reason, automatic=True)
    if not get_engine(db).frozen_thresholds:
        freeze(db, actor="engine", scope="thresholds", reason="threshold adaptation frozen after the safety rollback")
    logger.warning(reason)
    return {**hit, "reason": reason}


def catch_up(db: Session) -> int:
    """Learn every verdict never learned yet, in log order (startup; also after unfreeze). Verdicts a rollback
    dropped are not re-learned."""
    eng = get_engine(db)
    if eng.frozen:
        return 0
    done = ever_learned(events(db))
    todo = [v.id for v in db.query(Verdict).order_by(Verdict.created_at, Verdict.id).all() if v.id not in done]
    for vid in todo:
        learn_from_verdict(db, vid, rescore=False)
    rescore_open(db)
    return len(todo)


# -- knowledge-base operations (Phase 6) ------------------------------------------------------------------
def rollback(db: Session, to_version: int, actor: str, scope: str = "all", reason: str = "",
             automatic: bool = False) -> dict:
    """Restore the state of `to_version` (learners; and thresholds when scope='all'). History is kept."""
    if scope not in ("all", "learners"):
        raise ValueError("scope must be 'all' or 'learners'")
    if not 0 <= to_version <= current_version(db):
        raise ValueError(f"no KB version {to_version}")
    write_event(db, "rollback", actor=actor, payload={"to_version": int(to_version), "scope": scope,
                                                       "reason": reason, "automatic": automatic})
    eng = rebuild(db)
    _set_engine(db, eng)
    _refresh_thresholds(db)
    rescore_open(db)
    return {"kb_version": eng.kb_version, "to_version": int(to_version), "scope": scope}


def freeze(db: Session, actor: str, scope: str = "all", reason: str = "") -> None:
    """Frozen: verdicts are still recorded, but no learning (scope learning/all) and no threshold changes
    (scope thresholds/all)."""
    if scope not in ("all", "learning", "thresholds"):
        raise ValueError("scope must be all, learning or thresholds")
    write_event(db, "freeze", actor=actor, payload={"scope": scope, "reason": reason})
    get_engine(db)


def unfreeze(db: Session, actor: str, scope: str = "all", reason: str = "") -> int:
    """Unfreeze; verdicts recorded while learning was frozen are learned now (in log order)."""
    if scope not in ("all", "learning", "thresholds"):
        raise ValueError("scope must be all, learning or thresholds")
    write_event(db, "unfreeze", actor=actor, payload={"scope": scope, "reason": reason})
    return catch_up(db)


def diff(db: Session, v1: int, v2: int) -> dict:
    from app.nirikshak_ai.knowledge_base import diff as state_diff
    s1, s2 = rebuild(db, v1).state_dict(), rebuild(db, v2).state_dict()
    t1, t2 = derive(events(db, v1))["thresholds"], derive(events(db, v2))["thresholds"]
    lo, hi = sorted((v1, v2))
    between = [{"version": e.version, "event_type": e.event_type, "actor": e.actor}
               for e in events(db, hi) if e.version > lo]
    return {"v1": v1, "v2": v2, "events_between": between, "state": state_diff(s1, s2),
            "thresholds": {f"{k[0]} @ {k[1]}": {"v1": t1.get(k), "v2": t2.get(k)}
                           for k in sorted(set(t1) | set(t2)) if t1.get(k) != t2.get(k)}}


def _row(o, cols) -> dict:
    out = {}
    for c in cols:
        v = getattr(o, c)
        out[c] = v.isoformat() if isinstance(v, (datetime, date)) else v
    return out


VERDICT_COLS = ("id", "alert_id", "label", "source", "reviewer", "weight", "sebi_order_ref", "sebi_order_date",
                "sebi_order_url", "notes", "created_at", "supersedes_verdict_id")
KB_COLS = ("version", "created_at", "event_type", "actor", "payload", "evidence", "metrics_before", "metrics_after")


def export_kb(db: Session, path: str, who: str = "", real_names: bool = False) -> dict:
    """Audit export (JSON): the verdict log, the KB event log and the current state. Names are tokens unless `real_names`."""
    import json
    from app.services import presentation_service as ps
    doc = {"exported_at": datetime.utcnow().isoformat(), "schema_version": SCHEMA_VERSION,
           "verdicts": [_row(v, VERDICT_COLS) for v in db.query(Verdict).order_by(Verdict.created_at, Verdict.id)],
           "kb_versions": [_row(e, KB_COLS) for e in events(db)], "state": get_engine(db).state_dict()}
    if real_names:
        ps.record_reveal(db, "AI knowledge export", who, len(doc["verdicts"]))
    else:
        doc = ps.masker(db)(doc)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, sort_keys=True)
    return {"verdicts": len(doc["verdicts"]), "kb_versions": len(doc["kb_versions"]), "path": path}


def import_kb(db: Session, path: str) -> dict:
    """Load an export into a database with no verdicts / KB events yet (alerts must exist). The state is then
    rebuilt from the imported logs and must equal the exported state."""
    import json
    if db.query(Verdict).count() or db.query(KbVersion).count():
        raise ValueError("import needs a database without verdicts or KB events")
    doc = json.load(open(path, encoding="utf-8"))
    missing = [v["alert_id"] for v in doc["verdicts"] if db.get(Alert, v["alert_id"]) is None]
    if missing:
        raise ValueError(f"{len(missing)} verdict(s) refer to alerts not in this database")
    parse = lambda s: datetime.fromisoformat(s) if s else None
    for v in doc["verdicts"]:
        db.add(Verdict(**{**v, "created_at": parse(v["created_at"]),
                          "sebi_order_date": date.fromisoformat(v["sebi_order_date"]) if v["sebi_order_date"] else None}))
    for e in doc["kb_versions"]:
        db.add(KbVersion(**{**e, "created_at": parse(e["created_at"])}))
    db.commit()
    vs.rebuild_cases(db)
    reset_cache()
    eng = get_engine(db)
    import json as _j
    same = _j.dumps(eng.state_dict(), sort_keys=True) == _j.dumps(doc["state"], sort_keys=True)
    _refresh_thresholds(db)
    return {"verdicts": len(doc["verdicts"]), "kb_versions": len(doc["kb_versions"]), "state_matches": same}


def _refresh_thresholds(db: Session) -> None:
    from app.services import threshold_service
    threshold_service.refresh(db)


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
    a.ai_trained_n = res["trained_on_n"]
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
    st["frozen"] = {"learning": bool(eng.frozen), "thresholds": bool(getattr(eng, "frozen_thresholds", False))}
    st["verdicts_recorded"] = db.query(Verdict).count()
    auto = (db.query(KbVersion).filter(KbVersion.event_type == "rollback").order_by(KbVersion.version.desc()).first())
    st["safety_rollback"] = ({"version": auto.version, **auto.payload}
                             if auto is not None and (auto.payload or {}).get("automatic") else None)
    drift = (db.query(KbVersion).filter(KbVersion.event_type == "drift_detected").order_by(KbVersion.version.desc())
             .limit(20).all())
    st["drift_events"] = [{"version": e.version, **e.payload} for e in drift]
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
    if eng.frozen:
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


# -- desktop-facing helpers (Phase 7) -------------------------------------------------------------------
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
TOOLTIP = "Learned from {n} human/SEBI verdicts. Not a legal determination."


def ai_label(probability, status, trained_n, kb_version, needed: int = 30, readiness: Optional[str] = None) -> str:
    """The Alerts view 'AI' cell: '62% (n=140, kb v318)' or '— (34/30 verdicts · 0/8 confirmed · 34/8 false positive)'."""
    if status == "active" and probability is not None:
        return f"{probability:.0%} (n={trained_n}, kb v{kb_version})"
    return f"— ({readiness or f'{trained_n or 0}/{needed} verdicts'})"


def readiness_by_pattern(db: Session) -> dict:
    """{pattern: readiness text} for every pattern with a model; other patterns have 0 of everything."""
    from app.nirikshak_ai.models import readiness_text
    st = get_engine(db).status()
    cs = st["cold_start"]
    out = {p: readiness_text(d["verdicts"], d["confirmed"], d["false_positive"], cs["min_verdicts"], cs["min_per_class"])
           for p, d in st["patterns"].items()}
    out[None] = readiness_text(0, 0, 0, cs["min_verdicts"], cs["min_per_class"])
    return out


QUEUE_ORDERS = ("uncertain", "urgent")


def review_queue(db: Session, limit: int = 200, order: str = "uncertain", source: Optional[str] = None) -> dict:
    """
    Open alerts without an effective verdict.
      order="uncertain" (default, best for teaching the AI): AI probability closest to 0.5 first (a pattern the
                        AI isn't trained for counts as fully uncertain), then case_priority, then severity.
      order="urgent":   case_priority (L5 fusion) first, then severity.
    """
    if order not in QUEUE_ORDERS:
        raise ValueError(f"order must be one of {QUEUE_ORDERS}")
    eng = get_engine(db)
    rescore_open(db)
    ready = readiness_by_pattern(db)
    done = {r[0] for r in db.query(Verdict.alert_id).distinct()}
    rows, sources = [], set()
    for a in db.query(Alert).filter(Alert.status != "closed").all():
        if a.id in done:
            continue
        sources.add(a.source)
        if source and a.source != source:
            continue
        p = a.ai_probability if a.ai_status == "active" else None
        unc = 0.0 if p is None else abs(p - 0.5)
        inst = db.get(Instrument, a.instrument_id)
        pr = eng.priority(_features(db, a), a.pattern_type)
        rows.append({"case_priority": pr["case_priority"], "breakdown": breakdown_text(pr["breakdown"]), "id": a.id, "symbol": inst.symbol if inst else "?", "pattern_type": a.pattern_type,
                     "severity": a.severity, "score": a.score, "event_date": a.event_date.isoformat() if a.event_date else "",
                     "ai_probability": p, "ai_status": a.ai_status, "ai_trained_n": a.ai_trained_n,
                     "ai": ai_label(p, a.ai_status, a.ai_trained_n, a.ai_kb_version, eng.models.min_verdicts,
                                   ready.get(a.pattern_type, ready[None])),
                     "source": a.source, "uncertainty": round(unc, 4),
                     "_rank": ((unc, -pr["case_priority"], SEVERITY_RANK.get(a.severity, 9), a.id) if order == "uncertain"
                               else (-pr["case_priority"], SEVERITY_RANK.get(a.severity, 9), unc, a.id))})
    rows.sort(key=lambda r: r.pop("_rank"))
    st = eng.status()
    return {"rows": rows[:limit], "total": len(rows), "learned": st["learned"], "learned_demo": st["learned_demo"],
            "kb_version": eng.kb_version, "frozen": bool(eng.frozen), "fusion": st["fusion"], "order": order,
            "source": source, "sources": sorted(sources)}


def breakdown_text(br: dict) -> str:
    """'detector 52% · anomaly 48%' — the share of case_priority each layer contributed."""
    tot = sum(br.values())
    return " · ".join(f"{k} {v / tot:.0%}" for k, v in sorted(br.items(), key=lambda kv: -kv[1]) if v > 0) if tot else "—"


def review_detail(db: Session, alert_id: str) -> dict:
    a = db.get(Alert, alert_id)
    res = assess(db, alert_id)
    return {"alert_id": alert_id, "explanation": a.explanation, "score": a.score, "severity": a.severity,
            "pattern_type": a.pattern_type, "source": a.source, "assessment": res}


def submit_review(db: Session, alert_id: str, label: str, reviewer: str, notes: str = "") -> dict:
    """Write an analyst verdict (append-only) — the engine learns from it right away."""
    if not (reviewer or "").strip():
        raise vs.VerdictError("Set your reviewer name in Settings before writing verdicts.")
    v = vs.record_verdict(db, alert_id, label, "analyst", reviewer, notes=notes)
    return {"verdict_id": v.id, "kb_version": get_engine(db).kb_version, "status": status(db)}


def kb_timeline(db: Session, event_type: Optional[str] = None, limit: int = 1000) -> list:
    q = db.query(KbVersion).order_by(KbVersion.version.desc())
    if event_type:
        q = q.filter(KbVersion.event_type == event_type)
    out = []
    for e in q.limit(limit).all():
        p = e.payload or {}
        what = (p.get("reason") or (f"{p.get('label')} on {p.get('pattern_type')}" if e.event_type == "verdict_learned"
                                    else ", ".join(f"{k}={v}" for k, v in p.items() if not isinstance(v, (dict, list)))))
        out.append({"version": e.version, "created_at": e.created_at.isoformat(timespec="seconds"),
                    "event_type": e.event_type, "actor": e.actor, "summary": str(what)[:300],
                    "evidence_n": len(e.evidence or [])})
    return out
