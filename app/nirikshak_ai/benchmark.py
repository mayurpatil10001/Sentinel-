"""
Synthetic injection benchmark (architecture Part 3) — a daily, label-free
regression test. It does NOT prove real-world accuracy (the UI says so).

For each template, a seeded sample of quiet instruments in today's REAL data
gets the template injected into a copy of the day; a throw-away copy of the
model scores that copy (nothing is learned). recall@K = share of injected
instruments in the top K by anomaly score; separation = (mean injected
score − mean of the rest) / sd of the rest.

Templates are end-of-day feature proxies (this tier has no order book):
  pump              return +8 %, volume ×5, delivery +15 pp
  volume_delivery   volume ×4 with delivery % falling to 8 %
  oi_concentration  OI change +50 % (instruments with F&O data only)
  pinning           intraday range ×0.15 with volume ×2.5
  basis_distortion  futures basis +3 % of spot (instruments with F&O data only)
"""
from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np

from app.nirikshak_ai.normality.features import DayData

TEMPLATES = ("pump", "volume_delivery", "oi_concentration", "pinning", "basis_distortion")


def inject(dd: DayData, rows: np.ndarray, template: str) -> DayData:
    d = replace(dd, close=dd.close.copy(), high=dd.high.copy(), low=dd.low.copy(), volume=dd.volume.copy(),
                turnover=dd.turnover.copy(), delivery_pct=dd.delivery_pct.copy(), oi_change=dd.oi_change.copy(),
                basis=dd.basis.copy())
    if template == "pump":
        d.close[rows] *= 1.08
        d.high[rows] = np.maximum(d.high[rows] * 1.08, d.close[rows])
        d.low[rows] *= 1.08
        d.volume[rows] *= 5
        d.turnover[rows] *= 5.4
        d.delivery_pct[rows] = np.minimum(d.delivery_pct[rows] + 15, 100)
    elif template == "volume_delivery":
        d.volume[rows] *= 4
        d.turnover[rows] *= 4
        d.delivery_pct[rows] = 8.0
    elif template == "oi_concentration":
        d.oi_change[rows] = 0.5
    elif template == "pinning":
        mid = d.close[rows]
        d.high[rows] = mid + (d.high[rows] - mid) * 0.15
        d.low[rows] = mid - (mid - d.low[rows]) * 0.15
        d.volume[rows] *= 2.5
        d.turnover[rows] *= 2.5
    elif template == "basis_distortion":
        d.basis[rows] = np.nan_to_num(d.basis[rows]) + 0.03
    else:
        raise ValueError(f"unknown template {template}")
    return d


def _score_copy(brain, dd: DayData, last_close=None) -> np.ndarray:
    clone = copy.deepcopy(brain)
    clone.l1.last_day = None       # scoring a copy of today again; the clone is thrown away
    clone.l3.last_day = None
    if last_close is not None:
        clone.l1.last_close = dict(last_close)
    return clone.step(dd).anomaly_score


def run_benchmark(brain, dd: DayData, quiet: np.ndarray, seed: int, k: int = 20, n_per_template: int = 10,
                  last_close=None) -> dict:
    """quiet: row indices eligible for injection (e.g. instruments with low anomaly today)."""
    rng = np.random.default_rng(seed)
    out = {}
    for t in TEMPLATES:
        pool = quiet
        if t in ("oi_concentration", "basis_distortion"):
            pool = pool[~np.isnan(dd.basis[pool] if t == "basis_distortion" else dd.oi_change[pool])]
        if len(pool) < n_per_template:
            out[t] = {"recall_at_k": None, "separation": None, "note": "not enough eligible instruments"}
            continue
        rows = np.sort(rng.choice(pool, n_per_template, replace=False))
        s = np.nan_to_num(_score_copy(brain, inject(dd, rows, t), last_close), nan=-np.inf)
        order = np.argsort(-s, kind="stable")
        rank = np.empty(len(s), dtype=np.int64)
        rank[order] = np.arange(1, len(s) + 1)            # 1 = most anomalous
        top = set(order[:k].tolist())
        rest = np.setdiff1d(np.arange(len(s)), rows)
        finite = s[rest][np.isfinite(s[rest])]
        sd = float(np.std(finite)) if len(finite) > 1 else 0.0
        inj = s[rows][np.isfinite(s[rows])]
        out[t] = {"recall_at_k": len(top & set(rows.tolist())) / n_per_template,
                  "separation": (float(np.mean(inj) - np.mean(finite)) / sd) if sd > 0 and len(inj) else None,
                  "ranks": rank[rows].tolist(), "rows": rows.tolist(), "n_instruments": len(s)}
    recalls = [v["recall_at_k"] for v in out.values() if v["recall_at_k"] is not None]
    return {"k": k, "seed": seed, "templates": out, "mean_recall_at_k": float(np.mean(recalls)) if recalls else None,
            "synthetic": True}
