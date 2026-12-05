import logging
import os
from datetime import datetime
from pathlib import Path

from sqlalchemy import DateTime, Float, Integer, bindparam, create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker

from app.db.models import Base

logger = logging.getLogger(__name__)

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite:///./sentinel_dev.db")

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args)


def enable_sqlite_pragmas(eng) -> None:
    """
    WAL lets readers and one writer work at the same time (UI thread, scheduler
    thread, API server); busy_timeout makes a writer wait up to 5 s for a lock
    instead of failing immediately with "database is locked".
    """
    if eng.dialect.name != "sqlite":
        return

    @event.listens_for(eng, "connect")
    def _set_pragmas(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.close()


enable_sqlite_pragmas(engine)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Placeholder written by an earlier version of this migration
# (ALTER TABLE ... DEFAULT '2000-01-01'). Rows carrying it never got a real date.
_PLACEHOLDER_EVENT_DATE = "2000-01-01"
_EVENT_DATE_INDEX = "uq_alert_instrument_pattern_eventdate"

# Merges done by the migration are recorded here (gitignored runtime/ dir),
# mirroring the harm-guard audit log. Override with SENTINEL_MIGRATION_AUDIT_LOG.
_MIGRATION_AUDIT_LOG = Path(
    os.environ.get("SENTINEL_MIGRATION_AUDIT_LOG", "runtime/migration_audit.log")
)


def init_db(bind=None):
    bind = bind or engine
    # Models defined outside app/db/models.py must be imported so create_all
    # sees them; otherwise a fresh DB (e.g. the desktop app's) lacks the table.
    import app.security.access_log  # noqa: F401  (EvidenceAccessLog)
    Base.metadata.create_all(bind=bind)
    _safe_migrate_columns(bind)


def _migrate_detector_candidates(bind) -> None:
    """
    detector_candidates gained `symbol` (EOD near-misses) and a nullable instrument_id. SQLite can't change a
    column's nullability, so an older table is rebuilt by COPYING every row (symbol filled from instruments);
    nothing is dropped before the copy has succeeded, all in one transaction.
    """
    insp = inspect(bind)
    if "detector_candidates" not in insp.get_table_names():
        return
    if "symbol" in {c["name"] for c in insp.get_columns("detector_candidates")}:
        return
    from app.db.models import DetectorCandidate
    cols = ["id", "instrument_id", "pattern_type", "threshold_name", "segment", "value", "threshold_value",
            "event_date", "evidence", "source", "created_at", "review_label", "reviewer", "review_notes", "reviewed_at"]
    with bind.begin() as conn:
        conn.execute(text("ALTER TABLE detector_candidates RENAME TO detector_candidates_pre_symbol"))
        for ix in inspect(conn).get_indexes("detector_candidates_pre_symbol"):
            conn.execute(text(f'DROP INDEX IF EXISTS "{ix["name"]}"'))
        DetectorCandidate.__table__.create(conn)
        conn.execute(text(
            f"INSERT INTO detector_candidates (symbol, {', '.join(cols)}) "
            f"SELECT COALESCE(i.symbol, o.instrument_id), {', '.join('o.' + c for c in cols)} "
            "FROM detector_candidates_pre_symbol o LEFT JOIN instruments i ON i.id = o.instrument_id"))
        n_old = conn.execute(text("SELECT COUNT(*) FROM detector_candidates_pre_symbol")).scalar()
        n_new = conn.execute(text("SELECT COUNT(*) FROM detector_candidates")).scalar()
        if n_old != n_new:
            raise RuntimeError(f"detector_candidates migration copied {n_new} of {n_old} rows; rolled back")
        conn.execute(text("DROP TABLE detector_candidates_pre_symbol"))


def _safe_migrate_columns(bind=None):
    """Ensure newly added columns exist in older SQLite database files."""
    bind = bind or engine
    _migrate_detector_candidates(bind)
    inspector = inspect(bind)
    existing_tables = inspector.get_table_names()

    with bind.connect() as conn:
        if "instruments" in existing_tables:
            inst_cols = {col["name"] for col in inspector.get_columns("instruments")}
            if "source" not in inst_cols:
                conn.execute(text("ALTER TABLE instruments ADD COLUMN source VARCHAR(32) DEFAULT 'synthetic_demo'"))
                conn.commit()

        if "scan_runs" in existing_tables:
            scan_cols = {c["name"] for c in inspector.get_columns("scan_runs")}
            for col, ddl in (("basis_checks", "INTEGER"), ("providers", "TEXT"), ("data_quality", "VARCHAR(16)"),
                             ("data_quality_detail", "VARCHAR(1024)")):
                if col not in scan_cols:
                    conn.execute(text(f"ALTER TABLE scan_runs ADD COLUMN {col} {ddl}"))
            conn.commit()

        if "alerts" in existing_tables:
            alert_cols = {col["name"] for col in inspector.get_columns("alerts")}
            if "event_date" not in alert_cols:
                # No default: rows stay NULL until the backfill below gives them
                # their real IST trading date.
                conn.execute(text("ALTER TABLE alerts ADD COLUMN event_date DATE"))
            if "last_seen_at" not in alert_cols:
                conn.execute(text("ALTER TABLE alerts ADD COLUMN last_seen_at DATETIME"))
            if "occurrences" not in alert_cols:
                conn.execute(text("ALTER TABLE alerts ADD COLUMN occurrences INTEGER DEFAULT 1"))
            if "source" not in alert_cols:
                conn.execute(text("ALTER TABLE alerts ADD COLUMN source VARCHAR(32) DEFAULT 'synthetic_demo'"))
            if "ml_anomaly_score" not in alert_cols:
                conn.execute(text("ALTER TABLE alerts ADD COLUMN ml_anomaly_score FLOAT"))
            if "score_method" not in alert_cols:
                conn.execute(text("ALTER TABLE alerts ADD COLUMN score_method VARCHAR(32)"))
            for col, typ in (("ai_probability", "FLOAT"), ("ai_status", "VARCHAR(32)"), ("ai_kb_version", "INTEGER"),
                             ("ai_explanation", "VARCHAR(4096)"), ("ai_scored_at", "DATETIME"),
                             ("ai_trained_n", "INTEGER"), ("clients_count", "INTEGER")):
                if col not in alert_cols:
                    conn.execute(text(f"ALTER TABLE alerts ADD COLUMN {col} {typ}"))
            conn.commit()

            # Backfill BEFORE the unique index is ensured, so the index never
            # sees placeholder dates.
            _backfill_alert_event_dates(conn)
            _ensure_event_date_unique_index(conn, bind)
            if "alert_status_events" in set(inspect(conn).get_table_names()):
                _move_escalation_notes(conn)
            conn.commit()


LEGACY_NOTE_MARKER = "\n[ESCALATION NOTE] "


def _move_escalation_notes(conn) -> None:
    """
    Older versions appended status notes to Alert.explanation as
    "\n[ESCALATION NOTE] <text>". Move each note, word for word, into
    alert_status_events (kind="legacy_note"; from/to status unknown) and
    restore the explanation to the detector's text. Every moved alert is
    written to the migration audit log. Idempotent: once moved, no markers remain.
    """
    import uuid

    rows = conn.execute(
        text("SELECT id, explanation, last_seen_at, detected_at FROM alerts "
             "WHERE explanation LIKE :pat").columns(last_seen_at=DateTime, detected_at=DateTime),
        {"pat": "%[ESCALATION NOTE]%"},
    ).mappings().all()
    for row in rows:
        parts = row["explanation"].split(LEGACY_NOTE_MARKER)
        base, notes = parts[0], [n.strip() for n in parts[1:] if n.strip()]
        if not notes:
            continue
        when = row["last_seen_at"] or row["detected_at"] or datetime.utcnow()
        for note in notes:
            conn.execute(
                text("INSERT INTO alert_status_events "
                     "(id, alert_id, kind, from_status, to_status, reason, outcome, actor, created_at) "
                     "VALUES (:id, :a, 'legacy_note', NULL, NULL, :r, NULL, :actor, :t)").bindparams(
                    bindparam("t", type_=DateTime)),
                {"id": str(uuid.uuid4()), "a": row["id"], "r": note,
                 "actor": "migrated from explanation", "t": when},
            )
        conn.execute(text("UPDATE alerts SET explanation = :e WHERE id = :id"),
                     {"e": base, "id": row["id"]})
        _MIGRATION_AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(_MIGRATION_AUDIT_LOG, "a", encoding="utf-8") as f:
            f.write(f"{datetime.utcnow().isoformat(timespec='milliseconds')}Z | event=escalation_notes_moved | "
                    f"alert_id={row['id']} | notes_moved={len(notes)}\n")
    if rows:
        logger.info("Moved escalation notes of %d alert(s) into alert_status_events.", len(rows))


def _audit_merge(keeper_id: str, merged: list[dict], event_date: str) -> None:
    _MIGRATION_AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
    ts = datetime.utcnow().isoformat(timespec="milliseconds") + "Z"
    detail = "; ".join(
        f"id={m['id']} score={m['score']} occurrences={m['occurrences']} "
        f"status={m['status']} escalated_to_sebi={m['escalated_to_sebi']}"
        for m in merged
    )
    line = (
        f"{ts} | event=alert_event_date_merge | keeper_id={keeper_id} | "
        f"event_date={event_date} | merged=[{detail}]\n"
    )
    with open(_MIGRATION_AUDIT_LOG, "a", encoding="utf-8") as f:
        f.write(line)


def _backfill_alert_event_dates(conn) -> None:
    """
    Give every alert with a NULL or placeholder event_date its IST trading date
    (derived from window_start, which is stored as naive UTC).

    If that makes several rows share (instrument_id, pattern_type, event_date),
    they are merged into one: the highest-score row is kept, occurrences are
    summed, last_seen_at is the latest, escalated_to_sebi is kept if any row
    had it, and every merged-away ID is written to the migration audit log.
    Idempotent: a second run finds nothing to do.
    """
    from app.alerts.manager import _derive_event_date

    cols = "id, instrument_id, pattern_type, window_start, event_date, score, " \
           "occurrences, last_seen_at, detected_at, status, escalated_to_sebi"
    typed = dict(window_start=DateTime, last_seen_at=DateTime, detected_at=DateTime,
                 score=Float, occurrences=Integer)

    pending = conn.execute(
        text(f"SELECT {cols} FROM alerts "
             "WHERE event_date IS NULL OR event_date = :ph").columns(**typed),
        {"ph": _PLACEHOLDER_EVENT_DATE},
    ).mappings().all()
    if not pending:
        return

    groups: dict[tuple, list[dict]] = {}
    for row in pending:
        row = dict(row)
        if row["window_start"] is None:
            logger.error("Alert %s has no window_start; cannot derive event_date.", row["id"])
            continue
        row["new_date"] = _derive_event_date(row["window_start"]).isoformat()
        groups.setdefault((row["instrument_id"], row["pattern_type"], row["new_date"]), []).append(row)

    for (instrument_id, pattern_type, new_date), rows in groups.items():
        # Rows that already carry this real date also take part in the merge.
        rows += [dict(r) for r in conn.execute(
            text(f"SELECT {cols} FROM alerts WHERE instrument_id = :i "
                 "AND pattern_type = :p AND event_date = :d").columns(**typed),
            {"i": instrument_id, "p": pattern_type, "d": new_date},
        ).mappings().all()]

        if len(rows) > 1:
            rows.sort(key=lambda r: (-(r["score"] or 0.0), r["detected_at"] or datetime.max, r["id"]))
            keeper, merged = rows[0], rows[1:]
            occurrences = sum((r["occurrences"] or 1) for r in rows)
            seen = [r["last_seen_at"] for r in rows if r["last_seen_at"] is not None]
            escalated = any(bool(r["escalated_to_sebi"]) for r in rows)

            # Write the audit entry first: if anything below fails, the trail
            # still names every row involved.
            _audit_merge(keeper["id"], merged, new_date)
            logger.warning(
                "Merged %d alert rows into %s for %s/%s on %s: %s",
                len(merged), keeper["id"], instrument_id, pattern_type, new_date,
                [m["id"] for m in merged],
            )
            conn.execute(
                text("DELETE FROM alerts WHERE id IN :ids").bindparams(
                    bindparam("ids", expanding=True)
                ),
                {"ids": [m["id"] for m in merged]},
            )
            conn.execute(
                text("UPDATE alerts SET event_date = :d, occurrences = :o, "
                     "last_seen_at = :s, escalated_to_sebi = :e WHERE id = :id").bindparams(
                    bindparam("s", type_=DateTime)
                ),
                {"d": new_date, "o": occurrences, "s": max(seen) if seen else None,
                 "e": escalated, "id": keeper["id"]},
            )
        else:
            conn.execute(
                text("UPDATE alerts SET event_date = :d WHERE id = :id"),
                {"d": new_date, "id": rows[0]["id"]},
            )


def _ensure_event_date_unique_index(conn, bind) -> None:
    """
    Old databases got event_date via ALTER TABLE, so the model's unique
    constraint was never created for them. Add it as a unique index once the
    backfill has removed any collisions.
    """
    wanted = {"instrument_id", "pattern_type", "event_date"}
    inspector = inspect(conn)
    for uc in inspector.get_unique_constraints("alerts"):
        if set(uc["column_names"]) == wanted:
            return
    for ix in inspector.get_indexes("alerts"):
        if ix.get("unique") and set(ix["column_names"]) == wanted:
            return
    conn.execute(text(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_EVENT_DATE_INDEX} "
        "ON alerts (instrument_id, pattern_type, event_date)"
    ))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
