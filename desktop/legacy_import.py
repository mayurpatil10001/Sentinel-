"""
First-launch import of the API server's database (./sentinel_dev.db) into the
desktop database in %APPDATA%. Always a COPY (SQLite online backup, which also
picks up pages still in the -wal file); the source file is never moved or
modified. What was imported is logged.
"""
import logging
import sqlite3
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

LEGACY_NAME = "sentinel_dev.db"
# Tables whose rows count as "data" when deciding whether a DB is empty.
DATA_TABLES = ("instruments", "alerts", "orders", "trades", "scan_runs", "evidence_access_log")


def find_legacy_db(search_dirs) -> Optional[Path]:
    """First existing ./sentinel_dev.db in the given directories (cwd, repo root)."""
    for d in search_dirs:
        p = Path(d) / LEGACY_NAME
        if p.is_file():
            return p.resolve()
    return None


def table_counts(path: Path) -> dict:
    """Row counts of the data tables that exist in the SQLite file at `path`."""
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        existing = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return {t: con.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]
                for t in DATA_TABLES if t in existing}
    finally:
        con.close()


def is_empty(path: Path) -> bool:
    """True if the DB file does not exist or has no rows in any data table."""
    path = Path(path)
    if not path.exists() or path.stat().st_size == 0:
        return True
    return sum(table_counts(path).values()) == 0


def is_replay(path: Path) -> bool:
    """A database the real-data replay wrote to (tools/real_data_replay.py stamps it with `replay_marker`)."""
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='replay_marker'").fetchone() is not None
    finally:
        con.close()


def should_offer(legacy: Optional[Path], target: Path) -> bool:
    return (bool(legacy) and Path(legacy).resolve() != Path(target).resolve() and is_empty(target)
            and not is_replay(legacy))


def import_legacy_db(source: Path, target: Path) -> dict:
    """
    Copy `source` into `target` (overwriting the empty target). Returns the
    imported row counts per table and logs them. The source is opened
    read-only and left untouched.
    """
    source, target = Path(source), Path(target)
    if is_replay(source):
        raise ValueError(f"{source} was written by the real-data replay; its alerts are not live data")
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(f"file:{source.as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)
        removed = _drop_demo_rows(dst)
    finally:
        dst.close()
        src.close()
    if removed:
        logger.warning("Legacy import: dropped %d row(s) of demo/test symbols from the copy: %s",
                       sum(removed.values()), removed)
    counts = table_counts(target)
    logger.info("Imported legacy database %s -> %s (copy; source unchanged). Rows: %s",
                source, target, ", ".join(f"{t}={n}" for t, n in counts.items()) or "none")
    return counts


def _drop_demo_rows(con) -> dict:
    """Test / demo symbols were never live data: keep them out of the desktop's copy (the source is untouched)."""
    from app.services.live_guard import DEMO_SYMBOLS
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    marks = ",".join("?" * len(DEMO_SYMBOLS))
    syms = sorted(DEMO_SYMBOLS)
    out = {}
    with con:
        if "detector_candidates" in tables and "symbol" in {r[1] for r in con.execute("PRAGMA table_info(detector_candidates)")}:
            out["detector_candidates"] = con.execute(f"DELETE FROM detector_candidates WHERE symbol IN ({marks})", syms).rowcount
        if "alerts" in tables and "instruments" in tables:
            ids = f"SELECT id FROM instruments WHERE symbol IN ({marks})"
            for t in ("alert_status_events", "alert_features", "cases"):
                if t in tables:
                    con.execute(f"DELETE FROM {t} WHERE alert_id IN (SELECT id FROM alerts WHERE instrument_id IN ({ids}))", syms)
            if "verdicts" not in tables or not con.execute(
                    f"SELECT 1 FROM verdicts WHERE alert_id IN (SELECT id FROM alerts WHERE instrument_id IN ({ids}))", syms).fetchone():
                out["alerts"] = con.execute(f"DELETE FROM alerts WHERE instrument_id IN ({ids})", syms).rowcount
    return {k: v for k, v in out.items() if v}
