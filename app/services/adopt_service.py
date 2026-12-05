"""
Adopt the real-data replay's final champion into the desktop app, so the app doesn't start learning from zero.

The replay's outputs are only READ (its ai_stores.db is opened read-only; derived datasets are copied, never
moved). The app's own AI folder receives a copy of every model-store version (champion KB lineage, briefings,
model lab, pump-lifecycle and emerging-pattern state) and the replay's residuals / anomaly scores. Adoption
is refused when the app already has a champion (nothing is overwritten).
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path
from typing import Optional

from app.platform.adapters.laptop.sqlite_stores import SQLiteModelStore

KB = "kb"
MARK = "replay_adoption"        # model-store entry that keeps the "partial replay" label visible
DERIVED = ("residuals", "anomaly")


def _last_briefing_day(market_dir: Path) -> Optional[str]:
    f = market_dir / "replay" / "briefings.jsonl"
    if not f.exists():
        return None
    last = None
    with open(f, encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                last = line
    return json.loads(last).get("day") if last else None


def _last_ingested_day(market_dir: Path) -> Optional[str]:
    from app.ingest.state import IngestState
    if not (market_dir / "ingest_state.db").exists():
        return None
    days = [r["day"] for r in IngestState(market_dir).results("cm_bhavcopy")]
    return max(days).isoformat() if days else None


def _has_kb(db_path: Path) -> bool:
    if not db_path.exists():
        return False
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        return con.execute("SELECT 1 FROM sqlite_master WHERE name='model_versions'").fetchone() is not None and \
            con.execute("SELECT 1 FROM model_versions WHERE name = ? LIMIT 1", (KB,)).fetchone() is not None
    finally:
        con.close()


def status(market_dir, ai_dir) -> dict:
    """Is there a replay champion to adopt (partial = the replay stopped before the stored data ends), and does the app still have no champion of its own?"""
    market_dir, ai_dir = Path(market_dir), Path(ai_dir)
    same = market_dir.resolve() == ai_dir.resolve()
    last_b, last_i = _last_briefing_day(market_dir), _last_ingested_day(market_dir)
    finished = bool(last_b and last_i and last_b >= last_i)
    return {"replay_last_day": last_b, "data_last_day": last_i, "replay_finished": finished,
            "replay_has_champion": _has_kb(market_dir / "ai_stores.db"),
            "app_has_champion": _has_kb(ai_dir / "ai_stores.db"), "same_folder": same,
            "partial": not finished, "offer": bool(last_b) and not same and _has_kb(market_dir / "ai_stores.db")
            and not _has_kb(ai_dir / "ai_stores.db")}


def adopt(market_dir, ai_dir) -> dict:
    market_dir, ai_dir = Path(market_dir), Path(ai_dir)
    st = status(market_dir, ai_dir)
    if st["same_folder"]:
        raise ValueError("the app already uses the replay's folder")
    if not st["replay_has_champion"]:
        raise ValueError("the replay folder has no champion model")
    if st["app_has_champion"]:
        raise ValueError("the app already has its own champion; nothing was changed")
    src = sqlite3.connect(f"file:{(market_dir / 'ai_stores.db').as_posix()}?mode=ro", uri=True)
    try:
        rows = src.execute("SELECT name, version, state_json, meta_json, created_at FROM model_versions "
                           "ORDER BY name, version").fetchall()
    finally:
        src.close()
    ai_dir.mkdir(parents=True, exist_ok=True)
    SQLiteModelStore(str(ai_dir / "ai_stores.db"))                     # creates the app's schema
    dst = sqlite3.connect(str(ai_dir / "ai_stores.db"))
    try:
        with dst:
            dst.executemany("INSERT INTO model_versions VALUES (?, ?, ?, ?, ?)", rows)
    finally:
        dst.close()
    copied = {}
    for ds in DERIVED:
        s, d = market_dir / "market" / ds, ai_dir / "market" / ds
        if s.is_dir() and not d.exists():
            shutil.copytree(s, d)
            copied[ds] = sum(1 for _ in d.iterdir())
    SQLiteModelStore(str(ai_dir / "ai_stores.db")).save(MARK, {"partial": st["partial"],
                                                               "replay_last_day": st["replay_last_day"]})
    return {"partial": st["partial"], "model_versions": len(rows), "names": sorted({r[0] for r in rows}), "copied_days": copied,
            "replay_last_day": st["replay_last_day"]}


MERGED = ("daily_briefing", "model_lab")     # history shown in the app; one entry per day


def _backup(ai_db: Path, backups: Path, stamp: str) -> Path:
    backups.mkdir(parents=True, exist_ok=True)
    out = backups / f"ai_stores_{stamp}_before_replay_adoption.db"
    src, dst = sqlite3.connect(str(ai_db)), sqlite3.connect(str(out))
    try:
        src.backup(dst)                      # consistent copy even with a WAL
    finally:
        src.close()
        dst.close()
    return out


def adopt_final(market_dir, ai_dir, backups, now) -> dict:
    """
    Adopt only the replay's final champion state, its Model Lab history and briefings (2026-12-05), on top of an app
    that already has a champion. The app's store is backed up first and the backup recorded as a KB event; the
    app's own KB versions stay (rollback), and for days both have, the app's own briefing / Model Lab entry wins
    (its alerts came from it). The replay's store is only read.
    """
    from app.nirikshak_ai.daily_loop import EVENTS
    market_dir, ai_dir = Path(market_dir), Path(ai_dir)
    st = status(market_dir, ai_dir)
    if st["same_folder"]:
        raise ValueError("the app already uses the replay's folder")
    if not st["replay_has_champion"]:
        raise ValueError("the replay folder has no champion model")
    ai_db = ai_dir / "ai_stores.db"
    ms = SQLiteModelStore(str(ai_db))
    own = ms.versions(KB)
    stamp = now.strftime("%Y%m%dT%H%M%S")
    backup = _backup(ai_db, Path(backups), stamp)
    ms.save(EVENTS, {"type": "champion_backup", "day": (ms.load(KB) or {}).get("day"), "at": now.isoformat(),
                     "actor": "system", "kb_version": own[-1] if own else None, "backup": str(backup),
                     "reason": "before adopting the real-data replay's final champion"})
    src = sqlite3.connect(f"file:{(market_dir / 'ai_stores.db').as_posix()}?mode=ro", uri=True)
    try:
        state_json, replay_v = src.execute("SELECT state_json, version FROM model_versions WHERE name = ? "
                                           "ORDER BY version DESC LIMIT 1", (KB,)).fetchone()
        merged = {n: [json.loads(r[0]) for r in src.execute(
            "SELECT state_json FROM model_versions WHERE name = ? ORDER BY version", (n,))] for n in MERGED}
    finally:
        src.close()
    state = json.loads(state_json)
    new_v = (own[-1] if own else 0) + 1
    # the replay's lineage names replay version numbers, which mean nothing here: the lineage restarts at this version
    state.setdefault("history", {})["lineage"] = [[state["day"], new_v]]
    assert ms.save(KB, state, meta={"day": state["day"], "decision": "adopted_from_replay",
                                     "replay_version": replay_v}) == new_v
    counts = {}
    for n in MERGED:
        mine = {x["day"]: x for x in (ms.load(n, v) for v in ms.versions(n))}
        rows = sorted({**{x["day"]: x for x in merged[n]}, **mine}.values(), key=lambda x: x["day"])
        with ms._conn() as con:
            con.execute("DELETE FROM model_versions WHERE name = ?", (n,))
            con.executemany("INSERT INTO model_versions VALUES (?, ?, ?, ?, ?)",
                            [(n, i, json.dumps(x, sort_keys=True), "{}", now.isoformat()) for i, x in enumerate(rows, 1)])
        counts[n] = {"replay": len(merged[n]), "app": len(mine), "kept": len(rows)}
    ms.save(MARK, {"partial": st["partial"], "replay_last_day": st["replay_last_day"], "final_only": True})
    ms.save(EVENTS, {"type": "replay_adopted", "day": state["day"], "at": now.isoformat(), "actor": "system",
                     "kb_version": new_v, "replay_kb_version": replay_v, "previous_kb_version": own[-1] if own else None,
                     "merged": counts})
    return {"backup": str(backup), "kb_version": new_v, "replay_kb_version": replay_v, "day": state["day"],
            "merged": counts}
