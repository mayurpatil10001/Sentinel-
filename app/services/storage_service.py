"""
Model-store retention. Every daily cycle saves a full JSON copy of each learned state (the KB is ~5 MB a day), so a
two-year replay held 719 KB copies (3.4 GB) plus 719 pump-lifecycle copies (0.7 GB). Only the latest is loaded,
except the versions the champion's lineage names (the multi-day benchmark restarts from one of them), so older
copies are thinned: all of the last `keep_last`, then every `keep_every`-th, none older than `max_versions` back.
Briefings, Model Lab and KB events are small and their history is shown, so they are never pruned.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

PRUNED = ("kb", "pump_lifecycle", "emerging_patterns")
DEFAULTS = {"keep_last": 20, "keep_every": 20, "max_versions": 250}


def keep(versions: list[int], referenced, keep_last: int, keep_every: int, max_versions: int) -> set[int]:
    if not versions:
        return set()
    top = versions[-1]
    out = set(versions[-keep_last:]) | (set(referenced) & set(versions)) | {top}
    out |= {v for v in versions if top - v < max_versions and keep_every and v % keep_every == 0}
    return out


def lineage_refs(ms) -> set[int]:
    kb = ms.load("kb") or {}
    return {int(v) for _day, v in (kb.get("history") or {}).get("lineage", [])}


def prune(ms, cfg: dict | None = None, vacuum: bool = False) -> dict:
    """Delete thinned-out versions of the large states. Stores without `delete_versions` (cluster stub) are left alone."""
    if not hasattr(ms, "delete_versions"):
        return {}
    cfg = {**DEFAULTS, **(cfg or {})}
    refs, out = lineage_refs(ms), {}
    for name in PRUNED:
        vs = ms.versions(name)
        drop = sorted(set(vs) - keep(vs, refs if name == "kb" else (), **cfg))
        if drop:
            ms.delete_versions(name, drop)
            out[name] = len(drop)
    if vacuum and getattr(ms, "path", None):
        con = sqlite3.connect(Path(ms.path))
        try:
            con.execute("VACUUM")
        finally:
            con.close()
    return out
