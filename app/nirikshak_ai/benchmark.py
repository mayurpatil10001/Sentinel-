"""
Synthetic injection benchmark (architecture Part 3) — a daily, label-free
regression test. It does NOT prove real-world accuracy (the UI says so).

Injections are sized in each feature's REAL cross-sectional spread that day:
for an injected instrument and feature f, the raw value is moved until its
peer z equals k · σ_f, where σ_f = 1.4826 · MAD of today's real peer z of f
and k is the strength (weak 3, medium 5, strong 8). The model being
evaluated provides the baseline and scale used for that, so nothing is a
fixed multiplier any more.

Single-day templates (direction per feature):
  pump              return +, volume +, turnover +, delivery % +
  volume_delivery   volume +, turnover +, delivery % −
  oi_concentration  OI change +            (F&O instruments only)
  basis_distortion  futures basis +        (F&O instruments only)
  pinning           intraday range −, volume +   — EOD APPROXIMATION of intraday pinning:
                                                    reported, NOT used for promotion
Multi-day templates (injected into the real history, scored on the final day):
  pump_multiday     10 accumulation days (volume +, delivery % −, return +, each 1.5–3σ),
                    then 3 markup days (return, volume, turnover at k)
  vdd_multiday      5 days of volume + / delivery % − at 1.5–3σ, then 1 day at k
recall@K = share of injected instruments in the top K of that day's ranking
(anomaly_score); the median rank of the injected instruments is reported too.
"""
from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np

from app.nirikshak_ai.normality.features import FEATURES, DayData, derive

STRENGTHS = {"weak": 3.0, "medium": 5.0, "strong": 8.0}
KS = (20, 50, 100)
SINGLE = {
    "pump": {"log_return": 1, "log_volume": 1, "log_turnover": 1, "delivery_pct": 1},
    "volume_delivery": {"log_volume": 1, "log_turnover": 1, "delivery_pct": -1},
    "oi_concentration": {"oi_change": 1},
    "basis_distortion": {"basis": 1},
    "pinning": {"range": -1, "log_volume": 1},
}
FO_ONLY = {"oi_concentration": "oi_change", "basis_distortion": "basis"}
NOT_FOR_PROMOTION = {"pinning": "EOD approximation, not used for promotion"}
MULTI = {
    "pump_multiday": {"days": 13, "build": {"log_volume": 1, "delivery_pct": -1, "log_return": 1, "log_turnover": 1},
                      "final_days": 3, "final": {"log_return": 1, "log_volume": 1, "log_turnover": 1}},
    "vdd_multiday": {"days": 6, "build": {"log_volume": 1, "log_turnover": 1, "delivery_pct": -1},
                     "final_days": 1, "final": {"log_volume": 1, "log_turnover": 1, "delivery_pct": -1}},
}
TEMPLATES = tuple(SINGLE) + tuple(MULTI)
_J = {f: i for i, f in enumerate(FEATURES)}


# ── sizing ────────────────────────────────────────────────────────────────────

def _view(brain, dd: DayData, last_close):
    """Peer z and scale of today's REAL data under `brain` (a throw-away copy: nothing is learned)."""
    c = copy.deepcopy(brain.l1)
    if last_close is not None:
        c.last_close = dict(last_close)
    X = derive(dd, np.array([c.last_close.get(s, np.nan) for s in dd.symbols]))
    idx, pidx = c.baselines.ensure(dd.symbols), c.peers.ensure(dd.symbols, dd.sector)
    z_raw, _mu, scale = c.baselines.score(idx, X)
    pz = c.peers.residuals(pidx, c.seasonality.adjust(c.seasonality.key(dd.day), z_raw))
    return pz, scale


def spread(pz: np.ndarray) -> np.ndarray:
    """Robust cross-sectional SD of each feature's peer z today (1.4826 · MAD)."""
    out = np.full(pz.shape[1], np.nan)
    for j in range(pz.shape[1]):
        v = pz[:, j][np.isfinite(pz[:, j])]
        if len(v) >= 10:
            out[j] = 1.4826 * np.median(np.abs(v - np.median(v)))
    return out


def _apply(dd: DayData, rows: np.ndarray, delta: dict) -> DayData:
    """Raw-feature deltas (in feature units) → a modified copy of the day."""
    d = replace(dd, close=dd.close.copy(), high=dd.high.copy(), low=dd.low.copy(), volume=dd.volume.copy(),
                turnover=dd.turnover.copy(), delivery_pct=dd.delivery_pct.copy(), oi_change=dd.oi_change.copy(),
                basis=dd.basis.copy())
    for f, dx in delta.items():
        dx = np.nan_to_num(dx)                      # a delta of 0 = feature left as it is
        if f == "log_return":
            m = np.exp(dx)
            d.close[rows] *= m
            d.high[rows] *= m
            d.low[rows] *= m
        elif f == "log_volume":
            d.volume[rows] *= np.exp(dx)
        elif f == "log_turnover":
            d.turnover[rows] *= np.exp(dx)
        elif f == "delivery_pct":
            d.delivery_pct[rows] = np.clip(d.delivery_pct[rows] + dx, 0.0, 100.0)
        elif f == "range":
            half = np.maximum((d.high[rows] - d.low[rows]) / 2.0 + dx * d.close[rows] / 2.0, 0.0)
            d.high[rows] = d.close[rows] + half
            d.low[rows] = np.maximum(d.close[rows] - half, 0.0)
        elif f in ("oi_change", "basis"):
            getattr(d, f)[rows] = getattr(d, f)[rows] + dx
    return d


def sized(brain, dd, rows, directions: dict, k, last_close):
    """Inject so that each listed feature's peer z becomes direction · k · σ_f (k scalar or per-row array)."""
    pz, scale = _view(brain, dd, last_close)
    sig = spread(pz)
    kk = np.broadcast_to(np.asarray(k, dtype=float), (len(rows),))
    delta = {}
    for f, sign in directions.items():
        j = _J[f]
        target = sign * kk * sig[j]
        cur = pz[rows, j]
        ok = np.isfinite(cur) & np.isfinite(scale[rows, j]) & np.isfinite(target)
        delta[f] = np.where(ok, (target - np.nan_to_num(cur)) * np.nan_to_num(scale[rows, j]), 0.0)
    return _apply(dd, rows, delta), {f: float(sig[_J[f]]) for f in directions}


# ── scoring ───────────────────────────────────────────────────────────────────

def _step_copy(brain, dd: DayData, last_close=None):
    clone = copy.deepcopy(brain)
    clone.l1.last_day = None       # scoring a copy of today again; the clone is thrown away
    clone.l3.last_day = None
    if last_close is not None:
        clone.l1.last_close = dict(last_close)
    return clone.step(dd)


def _score_copy(brain, dd: DayData, last_close=None) -> np.ndarray:
    return _step_copy(brain, dd, last_close).anomaly_score


def case_ranking(res, dd, case_signals=None, case_threshold: float = 3.0, fusion_weights=None) -> np.ndarray:
    """
    What an analyst sees: members = instruments with anomaly z above the case threshold OR an L2 detector
    signal; ordered by case_priority (fusion.py: detector, anomaly and CUSUM components with the current
    fusion weights; the verdict/weak heads are absent for injected rows). Non-members get −inf, so they never
    count as found. With the fixed weights this orders exactly like anomaly + detector.
    """
    a = np.nan_to_num(res.l3.anomaly_score, nan=0.0)
    z = np.nan_to_num(res.l3.anomaly_z, nan=-np.inf)
    det = np.zeros(len(a))
    if case_signals is not None:
        pos = {s: i for i, s in enumerate(res.l1.symbols)}
        for sig in case_signals(dd, res.l1):
            i = pos.get(sig["symbol"])
            if i is not None:
                det[i] = max(det[i], float(sig["score"]))
    member = (z > case_threshold) | (det > 0)
    from app.nirikshak_ai import fusion as fu
    w = fusion_weights or fu.FIXED
    cus = getattr(res.l1, "cusum", None)
    num = w["detector"] * np.clip(det, 0, 1) + w["anomaly"] * np.clip(a, 0, 1)
    den = w["detector"] + w["anomaly"]
    for k, c in enumerate(fu.CUSUM_NAMES):
        if cus is not None and w[c] > 0:
            num = num + w[c] * np.clip(np.nan_to_num(cus[:, k], nan=0.0) / fu.H_DECISION, 0, 1)
        den += w[c] if cus is not None else 0.0
    return np.where(member, num / den if den > 0 else 0.0, -np.inf)


def _ranked(s: np.ndarray, rows: np.ndarray) -> dict:
    s = np.nan_to_num(s, nan=-np.inf, neginf=-np.inf)
    found = np.isfinite(s[rows])
    order = np.argsort(-s, kind="stable")
    rank = np.empty(len(s), dtype=np.int64)
    rank[order] = np.arange(1, len(s) + 1)            # 1 = most anomalous
    r = np.where(found, rank[rows], len(s) + 1)          # not on the list → never found
    return {**{f"recall@{k}": float(np.mean(r <= k)) for k in KS}, "median_rank": float(np.median(r)),
            "ranks": r.tolist(), "rows": rows.tolist(), "n_instruments": len(s)}


def _pool(dd, quiet, template):
    f = FO_ONLY.get(template)
    return quiet[np.isfinite(getattr(dd, f)[quiet])] if f else quiet


def run_benchmark(brain, dd: DayData, quiet: np.ndarray, seed: int, strengths=tuple(STRENGTHS),
                  n_per_template: int = 10, last_close=None, templates=tuple(SINGLE), case_signals=None,
                  case_threshold: float = 3.0, fusion_weights=None) -> dict:
    """Single-day templates on today's real data. quiet: rows eligible for injection."""
    rng = np.random.default_rng(seed)
    out = {}
    for t in templates:
        pool = _pool(dd, quiet, t)
        if len(pool) < n_per_template:
            out[t] = {"note": "not enough eligible instruments"}
            continue
        rows = np.sort(rng.choice(pool, n_per_template, replace=False))
        out[t] = {}
        for name in strengths:
            inj, sig = sized(brain, dd, rows, SINGLE[t], STRENGTHS[name], last_close)
            res = _step_copy(brain, inj, last_close)
            out[t][name] = {**_ranked(res.anomaly_score, rows), "spread": sig,
                            "case": _ranked(case_ranking(res, inj, case_signals, case_threshold, fusion_weights), rows)}
        if t in NOT_FOR_PROMOTION:
            out[t]["note"] = NOT_FOR_PROMOTION[t]
    return {"seed": seed, "templates": out, "synthetic": True}


def run_multiday(start_brain, days: list, seed: int, strengths=tuple(STRENGTHS), n_per_template: int = 10,
                 templates=tuple(MULTI), case_signals=None, case_threshold: float = 3.0,
                 fusion_weights=None) -> dict:
    """
    Multi-day templates. start_brain = the model as it was before days[0]; days = the real DayData of the
    following days, oldest first. The trajectory is injected into copies of the template's last days, a copy
    of the model learns them as it would in production, and the final day is scored.
    """
    rng = np.random.default_rng(seed)
    out = {}
    for t in templates:
        spec = MULTI[t]
        n = spec["days"]
        if len(days) < n:
            out[t] = {"note": f"needs {n} days of history"}
            continue
        hist = days[-n:]
        base = copy.deepcopy(start_brain)
        for d in days[:-n]:                                  # bring the model up to the trajectory start
            base.step(d)
        first = hist[0].symbols
        rows0 = np.sort(rng.choice(len(first), n_per_template, replace=False))
        build_k = rng.uniform(1.5, 3.0, (n, n_per_template))
        out[t] = {}
        for name in strengths:
            clone = copy.deepcopy(base)
            for i, d in enumerate(hist):
                pos = {s: r for r, s in enumerate(d.symbols)}
                keep = np.array([first[r] in pos for r in rows0])
                use = np.array([pos[first[r]] for r in rows0[keep]], dtype=np.int64)
                final = i >= n - spec["final_days"]
                k = STRENGTHS[name] if final else build_k[i][keep]
                inj, _ = sized(clone, d, use, spec["final"] if final else spec["build"], k, None)
                res = clone.step(inj)
                if i == n - 1:
                    out[t][name] = {**_ranked(res.anomaly_score, use),
                                    "case": _ranked(case_ranking(res, inj, case_signals, case_threshold,
                                                                 fusion_weights), use)}
    return {"seed": seed, "templates": out, "synthetic": True}


def medium_recall(bench: dict, k: int = 100, on: str = "case"):
    """Mean medium-strength recall@k over the templates used for promotion (pinning excluded).
    on="case": on the case list analysts see (the promotion metric); on="l3": on the L3 ranking."""
    pick = (lambda r: r["case"]) if on == "case" else (lambda r: r)
    vals = [pick(v["medium"])[f"recall@{k}"] for t, v in bench["templates"].items()
            if t not in NOT_FOR_PROMOTION and isinstance(v, dict) and "medium" in v]
    return float(np.mean(vals)) if vals else None
