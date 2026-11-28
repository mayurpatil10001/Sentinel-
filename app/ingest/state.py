"""
Ingest bookkeeping in <data_dir>/ingest_state.db (SQLite, WAL):
  gate_results   one row per (day, source): passed?, row count, each check
  source_status  per source: ok / unavailable / error, with the reason
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS gate_results (
    day TEXT NOT NULL, source TEXT NOT NULL, passed INTEGER NOT NULL, rows INTEGER NOT NULL,
    checks_json TEXT NOT NULL, recorded_at TEXT NOT NULL, PRIMARY KEY (day, source));
CREATE TABLE IF NOT EXISTS day_flags (
    day TEXT PRIMARY KEY, flag TEXT NOT NULL, detail TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_status (
    source TEXT PRIMARY KEY, state TEXT NOT NULL, detail TEXT NOT NULL, updated_at TEXT NOT NULL);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class IngestState:
    def __init__(self, data_dir):
        self.path = Path(data_dir) / "ingest_state.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(_SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=5.0)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=5000")
        return c

    # gate results
    def record_gate(self, day: date, source: str, passed: bool, rows: int, checks: list) -> None:
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO gate_results VALUES (?, ?, ?, ?, ?, ?)",
                      (day.isoformat(), source, int(passed), rows, json.dumps(checks, sort_keys=True), _now()))

    def gate(self, day: date, source: str) -> Optional[dict]:
        with self._conn() as c:
            r = c.execute("SELECT passed, rows, checks_json FROM gate_results WHERE day = ? AND source = ?",
                          (day.isoformat(), source)).fetchone()
        return {"passed": bool(r[0]), "rows": r[1], "checks": json.loads(r[2])} if r else None

    def passed_row_counts(self, source: str, before: date, n: int = 20) -> list[int]:
        with self._conn() as c:
            return [r[0] for r in c.execute(
                "SELECT rows FROM gate_results WHERE source = ? AND passed = 1 AND day < ? "
                "ORDER BY day DESC LIMIT ?", (source, before.isoformat(), n))]

    def results(self, source: str) -> list[dict]:
        with self._conn() as c:
            return [{"day": date.fromisoformat(d), "passed": bool(p), "rows": n, "checks": json.loads(ch)}
                    for d, p, n, ch in c.execute(
                        "SELECT day, passed, rows, checks_json FROM gate_results WHERE source = ? ORDER BY day",
                        (source,))]

    def passed_days(self, source: str) -> set[date]:
        with self._conn() as c:
            return {date.fromisoformat(r[0]) for r in c.execute(
                "SELECT day FROM gate_results WHERE source = ? AND passed = 1", (source,))}

    # day flags (e.g. "possible_holiday_unconfirmed")
    def flag_day(self, day: date, flag: str, detail: str = "") -> None:
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO day_flags VALUES (?, ?, ?, ?)", (day.isoformat(), flag, detail, _now()))

    def day_flag(self, day: date) -> Optional[str]:
        with self._conn() as c:
            r = c.execute("SELECT flag FROM day_flags WHERE day = ?", (day.isoformat(),)).fetchone()
        return r[0] if r else None

    def flagged_days(self, flag: str) -> list[date]:
        with self._conn() as c:
            return [date.fromisoformat(r[0]) for r in c.execute(
                "SELECT day FROM day_flags WHERE flag = ? ORDER BY day", (flag,))]

    # source status
    def set_status(self, source: str, state: str, detail: str = "") -> None:
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO source_status VALUES (?, ?, ?, ?)", (source, state, detail, _now()))

    def status(self, source: str) -> Optional[dict]:
        with self._conn() as c:
            r = c.execute("SELECT state, detail, updated_at FROM source_status WHERE source = ?",
                          (source,)).fetchone()
        return {"state": r[0], "detail": r[1], "updated_at": r[2]} if r else None
