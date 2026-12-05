"""
Graph, feature and model stores on the laptop: tables in one SQLite file
(WAL, one connection per call so any thread may use them). Values are JSON.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable, Optional

from app.platform.ports import FeatureStore, GraphStore, ModelStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS graph_edges (
    src TEXT NOT NULL, dst TEXT NOT NULL, day TEXT NOT NULL, weight REAL NOT NULL,
    PRIMARY KEY (src, dst, day));
CREATE TABLE IF NOT EXISTS graph_links (
    src TEXT NOT NULL, hub TEXT NOT NULL, type TEXT NOT NULL, day TEXT NOT NULL, side TEXT NOT NULL, doc TEXT NOT NULL,
    PRIMARY KEY (src, hub, type, day, side, doc)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS ix_links_hub ON graph_links (hub);
CREATE TABLE IF NOT EXISTS features (
    entity TEXT NOT NULL, feature_set TEXT NOT NULL, as_of TEXT NOT NULL, values_json TEXT NOT NULL,
    PRIMARY KEY (entity, feature_set, as_of));
CREATE TABLE IF NOT EXISTS model_versions (
    name TEXT NOT NULL, version INTEGER NOT NULL, state_json TEXT NOT NULL, meta_json TEXT NOT NULL,
    created_at TEXT NOT NULL, PRIMARY KEY (name, version));
"""


class _SQLiteFile:
    _init_lock = threading.Lock()

    def __init__(self, path: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._init_lock, self._conn() as con:
            con.executescript(_SCHEMA)

    @contextmanager
    def _conn(self):
        """Commit (or roll back) AND close: `with sqlite3.connect()` alone only commits."""
        con = sqlite3.connect(self.path, timeout=5.0)
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA busy_timeout=5000")
            with con:
                yield con
        finally:
            con.close()


class SQLiteGraphStore(_SQLiteFile, GraphStore):
    def add_edges(self, edges: Iterable[tuple[str, str, float, date]]) -> None:
        rows = [(s, d, day.isoformat(), float(w)) for s, d, w, day in edges]
        with self._conn() as con:
            con.executemany(
                "INSERT INTO graph_edges VALUES (?, ?, ?, ?) "
                "ON CONFLICT(src, dst, day) DO UPDATE SET weight = weight + excluded.weight", rows)

    def edges(self, start: Optional[date] = None, end: Optional[date] = None) -> list[tuple[str, str, float]]:
        with self._conn() as con:
            return [tuple(r) for r in con.execute(
                "SELECT src, dst, SUM(weight) FROM graph_edges WHERE day >= ? AND day <= ? "
                "GROUP BY src, dst ORDER BY src, dst",
                ((start or date.min).isoformat(), (end or date.max).isoformat()))]

    def neighbours(self, node: str) -> list[str]:
        with self._conn() as con:
            return [r[0] for r in con.execute(
                "SELECT dst FROM graph_edges WHERE src = ? UNION SELECT src FROM graph_edges WHERE dst = ? "
                "ORDER BY 1", (node, node))]


    def add_links(self, links: Iterable[dict]) -> int:
        rows = [(x["src"], x["hub"], x["type"], x["day"].isoformat(), x["side"], x["doc"]) for x in links]
        with self._conn() as con:
            before = con.total_changes
            con.executemany("INSERT OR IGNORE INTO graph_links VALUES (?, ?, ?, ?, ?, ?)", rows)
            return con.total_changes - before

    def links(self, nodes: Iterable[str], start: Optional[date] = None, end: Optional[date] = None) -> list[dict]:
        nodes, rows = sorted(set(nodes)), set()
        span = ((start or date.min).isoformat(), (end or date.max).isoformat())
        with self._conn() as con:
            for i in range(0, len(nodes), 500):
                part = nodes[i:i + 500]
                for col in ("src", "hub"):
                    rows.update(con.execute(f"SELECT * FROM graph_links WHERE {col} IN ({','.join('?' * len(part))}) "
                                            "AND day BETWEEN ? AND ?", (*part, *span)))
        return [dict(zip(("src", "hub", "type", "day", "side", "doc"), (*r[:3], date.fromisoformat(r[3]), *r[4:])))
                for r in sorted(rows)]

    def clear_links(self) -> None:
        with self._conn() as con:
            con.execute("DELETE FROM graph_links")


class SQLiteFeatureStore(_SQLiteFile, FeatureStore):
    def put(self, entity: str, as_of: date, features: dict[str, float], feature_set: str = "v1") -> None:
        with self._conn() as con:
            con.execute("INSERT OR REPLACE INTO features VALUES (?, ?, ?, ?)",
                        (entity, feature_set, as_of.isoformat(), json.dumps(features, sort_keys=True)))

    def get(self, entity: str, as_of: date, feature_set: str = "v1") -> Optional[dict[str, float]]:
        with self._conn() as con:
            row = con.execute(
                "SELECT values_json FROM features WHERE entity = ? AND feature_set = ? AND as_of <= ? "
                "ORDER BY as_of DESC LIMIT 1", (entity, feature_set, as_of.isoformat())).fetchone()
        return json.loads(row[0]) if row else None


class SQLiteModelStore(_SQLiteFile, ModelStore):
    def save(self, name: str, state: dict, meta: Optional[dict] = None) -> int:
        state_json = json.dumps(state, sort_keys=True)  # TypeError for anything not JSON: binary serialisation is never used
        meta_json = json.dumps(meta or {}, sort_keys=True)
        with self._conn() as con:
            con.execute("BEGIN IMMEDIATE")
            version = con.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM model_versions WHERE name = ?",
                                  (name,)).fetchone()[0]
            con.execute("INSERT INTO model_versions VALUES (?, ?, ?, ?, ?)",
                        (name, version, state_json, meta_json, datetime.now(timezone.utc).isoformat()))
        return version

    def load(self, name: str, version: Optional[int] = None) -> Optional[dict]:
        with self._conn() as con:
            if version is None:
                row = con.execute("SELECT state_json FROM model_versions WHERE name = ? "
                                  "ORDER BY version DESC LIMIT 1", (name,)).fetchone()
            else:
                row = con.execute("SELECT state_json FROM model_versions WHERE name = ? AND version = ?",
                                  (name, version)).fetchone()
        return json.loads(row[0]) if row else None

    def versions(self, name: str) -> list[int]:
        with self._conn() as con:
            return [r[0] for r in con.execute(
                "SELECT version FROM model_versions WHERE name = ? ORDER BY version", (name,))]

    def delete_versions(self, name: str, versions: Iterable[int]) -> None:
        """Retention only (app/services/storage_service.py); version numbers are never reused (save takes MAX + 1)."""
        with self._conn() as con:
            con.executemany("DELETE FROM model_versions WHERE name = ? AND version = ?", [(name, int(v)) for v in versions])
