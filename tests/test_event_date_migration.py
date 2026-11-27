"""
tests/test_event_date_migration.py
==================================
Upgrade path for alerts.event_date (app/db/session.py).

  - An old DB with no event_date column gets each row's IST trading date.
  - Rows carrying the old '2000-01-01' placeholder are re-dated too.
  - Rows that collide on (instrument_id, pattern_type, event_date) are merged:
    highest score kept, occurrences summed, latest last_seen_at, merged IDs
    audited. Nothing is dropped silently.
  - Running the migration twice changes nothing.
"""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

import app.db.session as session_mod
from app.db.models import Alert, Base, Instrument, InstrumentType
from app.db.session import init_db

INSTR = "instr-1"

# Pre-event_date schema: what an old sentinel DB looked like.
OLD_ALERTS_DDL = """
CREATE TABLE alerts (
    id VARCHAR(36) PRIMARY KEY,
    instrument_id VARCHAR(36) NOT NULL REFERENCES instruments(id),
    pattern_type VARCHAR(64) NOT NULL,
    severity VARCHAR(16) NOT NULL,
    score FLOAT NOT NULL,
    accounts_involved JSON NOT NULL,
    window_start DATETIME NOT NULL,
    window_end DATETIME NOT NULL,
    explanation VARCHAR(4096) NOT NULL,
    detected_at DATETIME,
    status VARCHAR(16),
    escalated_to_sebi BOOLEAN,
    UNIQUE (instrument_id, pattern_type, window_start)
)
"""


@pytest.fixture
def audit_log(tmp_path, monkeypatch):
    path = tmp_path / "migration_audit.log"
    monkeypatch.setattr(session_mod, "_MIGRATION_AUDIT_LOG", path)
    return path


def _engine(tmp_path):
    return create_engine(f"sqlite:///{tmp_path / 'old.db'}")


def _old_db(tmp_path):
    eng = _engine(tmp_path)
    with eng.begin() as c:
        c.execute(text(
            "CREATE TABLE instruments (id VARCHAR(36) PRIMARY KEY, symbol VARCHAR(64) NOT NULL, "
            "exchange VARCHAR(16) NOT NULL, instrument_type VARCHAR(16) NOT NULL, created_at DATETIME)"
        ))
        c.execute(text(
            "INSERT INTO instruments (id, symbol, exchange, instrument_type) "
            "VALUES (:i, 'TESTCO', 'NSE', 'EQUITY')"), {"i": INSTR})
        c.execute(text(OLD_ALERTS_DDL))
    return eng


def _insert_old(eng, id_, pattern, window_start, score=0.6, escalated=False):
    with eng.begin() as c:
        c.execute(text(
            "INSERT INTO alerts (id, instrument_id, pattern_type, severity, score, "
            "accounts_involved, window_start, window_end, explanation, detected_at, "
            "status, escalated_to_sebi) VALUES (:id, :i, :p, 'medium', :s, '[]', :ws, :ws, "
            "'x', :ws, 'open', :e)"),
            {"id": id_, "i": INSTR, "p": pattern, "s": score, "ws": window_start, "e": escalated})


def _rows(eng):
    with eng.connect() as c:
        return [dict(r) for r in c.execute(text(
            "SELECT id, pattern_type, event_date, score, occurrences, last_seen_at, "
            "escalated_to_sebi FROM alerts ORDER BY id")).mappings()]


def test_old_db_gets_ist_event_dates(tmp_path, audit_log):
    eng = _old_db(tmp_path)
    # 20:00 UTC on the 20th is 01:30 IST on the 21st: the UTC date would be wrong.
    _insert_old(eng, "a-late", "volume_spike", "2026-11-20 20:00:00.000000")
    _insert_old(eng, "b-morning", "volume_spike", "2026-11-20 04:00:00.000000")

    init_db(eng)

    dates = {r["id"]: r["event_date"] for r in _rows(eng)}
    assert dates == {"a-late": "2026-11-21", "b-morning": "2026-11-20"}
    assert not audit_log.exists()


def test_colliding_rows_are_merged_and_audited(tmp_path, audit_log):
    eng = _old_db(tmp_path)
    # All three fall on IST 2026-11-20.
    _insert_old(eng, "low", "spoofing_layering", "2026-11-20 04:00:00.000000", score=0.5)
    _insert_old(eng, "high", "spoofing_layering", "2026-11-20 05:00:00.000000", score=0.9)
    _insert_old(eng, "mid", "spoofing_layering", "2026-11-20 06:00:00.000000", score=0.7, escalated=True)
    init_db(eng)  # adds columns; rows already merged on first pass

    rows = _rows(eng)
    assert [r["id"] for r in rows] == ["high"]
    keeper = rows[0]
    assert keeper["score"] == 0.9
    assert keeper["occurrences"] == 3
    assert keeper["escalated_to_sebi"] == 1

    log = audit_log.read_text(encoding="utf-8")
    assert "keeper_id=high" in log
    assert "id=low" in log and "id=mid" in log


def test_merge_sums_occurrences_and_keeps_latest_last_seen(tmp_path, audit_log):
    """Placeholder rows in a current-schema DB collide with a correctly dated row."""
    eng = _engine(tmp_path)
    Base.metadata.create_all(eng)
    with eng.begin() as c:
        c.execute(text(
            "INSERT INTO instruments (id, symbol, exchange, instrument_type, source) "
            "VALUES (:i, 'TESTCO', 'NSE', 'EQUITY', 'live_fyers')"), {"i": INSTR})

    def add(id_, event_date, score, occ, last_seen, ws="2026-11-20 04:00:00.000000"):
        with eng.begin() as c:
            c.execute(text(
                "INSERT INTO alerts (id, instrument_id, pattern_type, severity, score, "
                "accounts_involved, window_start, window_end, explanation, event_date, "
                "occurrences, last_seen_at, source, detected_at, status, escalated_to_sebi) "
                "VALUES (:id, :i, 'volume_spike', 'medium', :s, '[]', :ws, :ws, 'x', :d, "
                ":o, :ls, 'live_fyers', :ws, 'open', 0)"),
                {"id": id_, "i": INSTR, "s": score, "ws": ws, "d": event_date,
                 "o": occ, "ls": last_seen})

    add("real", "2026-11-20", 0.6, 2, "2026-11-20 06:00:00.000000")
    add("placeholder", "2000-01-01", 0.8, 3, "2026-11-20 09:00:00.000000",
        ws="2026-11-20 05:00:00.000000")

    init_db(eng)

    rows = _rows(eng)
    assert [r["id"] for r in rows] == ["placeholder"]  # higher score wins
    assert rows[0]["event_date"] == "2026-11-20"
    assert rows[0]["occurrences"] == 5
    assert rows[0]["last_seen_at"].startswith("2026-11-20 09:00:00")
    assert "keeper_id=placeholder" in audit_log.read_text(encoding="utf-8")
    assert "id=real" in audit_log.read_text(encoding="utf-8")


def test_migration_twice_changes_nothing(tmp_path, audit_log):
    eng = _old_db(tmp_path)
    _insert_old(eng, "x1", "spoofing_layering", "2026-11-20 04:00:00.000000", score=0.5)
    _insert_old(eng, "x2", "spoofing_layering", "2026-11-20 05:00:00.000000", score=0.9)
    _insert_old(eng, "y1", "volume_spike", "2026-11-21 04:00:00.000000")

    init_db(eng)
    first = _rows(eng)
    log_after_first = audit_log.read_text(encoding="utf-8")

    init_db(eng)
    assert _rows(eng) == first
    assert audit_log.read_text(encoding="utf-8") == log_after_first


def test_unique_index_enforced_after_upgrade(tmp_path, audit_log):
    eng = _old_db(tmp_path)
    _insert_old(eng, "x1", "volume_spike", "2026-11-20 04:00:00.000000")
    init_db(eng)

    with pytest.raises(IntegrityError):
        with eng.begin() as c:
            c.execute(text(
                "INSERT INTO alerts (id, instrument_id, pattern_type, severity, score, "
                "accounts_involved, window_start, window_end, explanation, event_date) "
                "VALUES ('dup', :i, 'volume_spike', 'medium', 0.5, '[]', "
                "'2026-11-20 07:00:00.000000', '2026-11-20 07:00:00.000000', 'x', '2026-11-20')"),
                {"i": INSTR})
