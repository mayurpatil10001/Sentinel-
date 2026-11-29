"""Knowledge-base helpers (build-prompt Phase 6): a readable diff between two engine states. Pure Python."""
from __future__ import annotations

import math


def _flatten(d, prefix="", out=None) -> dict:
    out = {} if out is None else out
    if isinstance(d, dict):
        for k, v in d.items():
            _flatten(v, f"{prefix}.{k}" if prefix else str(k), out)
    elif isinstance(d, list) and d and not isinstance(d[0], (dict, list)) and len(d) > 64:
        out[prefix] = ("list", len(d), sum(x for x in d if isinstance(x, (int, float)) and x == x))
    elif isinstance(d, list):
        for i, v in enumerate(d):
            _flatten(v, f"{prefix}[{i}]", out)
    else:
        out[prefix] = d
    return out


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-15)
    return a == b


def diff(state1: dict, state2: dict, limit: int = 200) -> dict:
    """Changed / added / removed leaves (large numeric lists summarised by length and sum)."""
    f1, f2 = _flatten(state1), _flatten(state2)
    changed = [{"key": k, "old": f1[k], "new": f2[k]} for k in sorted(f1.keys() & f2.keys()) if not _same(f1[k], f2[k])]
    added = sorted(f2.keys() - f1.keys())
    removed = sorted(f1.keys() - f2.keys())
    return {"n_changed": len(changed), "n_added": len(added), "n_removed": len(removed),
            "changed": changed[:limit], "added": added[:limit], "removed": removed[:limit]}
