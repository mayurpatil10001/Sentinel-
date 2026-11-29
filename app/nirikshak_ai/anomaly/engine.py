"""
L3 anomaly engine: one call per day.

    result = engine.step(day, symbols, x (N, F3), peer_group (N,))

x = anomaly.inputs.prepare output over L3_FEATURES: the 7 L1 peer residuals followed by the 3 CUSUM
persistence values (warm-up masked, capped at ±10). Missing features are NaN and stay masked — never 0.
Scores BEFORE learning (as L1 does).

Models
  Half-Space Trees   on the 5 CM residuals (every instrument has them); a row is scored only if it has
                     all of them. CUSUM values are not HST inputs (their warm-up would switch HST off/on)
  Mahalanobis        per peer group (market model until the group is warm), masked per row
  specialist         the largest |z| among the row's observed L1 residuals, Bonferroni-corrected for the
                     number observed: p = min(1, n · 2·Φ̄(|z|)), back to z — so one extreme feature isn't
                     diluted by the others (OI / basis jumps)

Fusion (fusion=; default DEFAULT_FUSION = coverage_percentile, chosen by the benchmark diagnosis)
  empirical            per-channel empirical tail p-values (joint, each |z|, each CUSUM) against a pooled
                       60-day reference, −log10(min p × channels), winner channel named
  coverage_robust_z    each joint model's score as a daily robust z, (s − median) / (1.4826·MAD),
                       capped ±10, averaged with coverage weights (share of the row's observed features the
                       model sees); final score = max(joint, specialist); the result says which won and the
                       feature that drove it
  coverage_percentile  daily percentile per model, coverage-weighted (no CUSUM features in L3)
  mean_z               plain mean of the model z's (no CUSUM features in L3)
anomaly_score ranks instruments; anomaly_z (z units: case threshold, quarantine, case volume) =
coverage-weighted model z, or max(that, specialist z) in the default mode.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

import numpy as np

from app.nirikshak_ai.anomaly.half_space_trees import HalfSpaceTrees
from app.nirikshak_ai.anomaly.inputs import L3_FEATURES, Z_CAP
from app.nirikshak_ai.anomaly.mahalanobis import PeerMahalanobis
from app.nirikshak_ai.normality.cusum import NAMES as CUSUM_NAMES
from app.nirikshak_ai.normality.features import FEATURES

STATE_VERSION = 5   # 5: empirical-calibration reference (4: CUSUM features, specialist, robust-z fusion)
CM_FEATURES = ("log_return", "log_volume", "delivery_pct", "log_turnover", "range")
FUSIONS = ("empirical", "coverage_robust_z", "coverage_percentile", "mean_z")
# Chosen by the 20-real-day benchmark diagnosis (docs/BENCHMARK_DIAGNOSIS.md, 2026-11-29): best medium-strength
# recall@100 on the case list (0.79 vs 0.74 mean_z, 0.50 empirical, 0.47 coverage_robust_z). The others stay
# selectable (config/daily_loop.yaml: l3_fusion).
DEFAULT_FUSION = "coverage_percentile"
# Empirical calibration: per-channel pooled reference over the previous REF_DAYS trading days (today
# excluded), kept as daily histograms over [0, 10] in EMP_BIN steps (60 days of raw values for ~1,900
# instruments × 11 channels would not fit in a daily KB snapshot). count(≥ v) uses the bin holding v
# (conservative: may count a few values just below v).
REF_DAYS, EMP_BIN = 60, 0.05
EMP_BINS = int(round(Z_CAP / EMP_BIN)) + 1
MIN_REF = 1000                       # a channel needs this many reference values before it can score
CHANNELS = ("joint",) + tuple(FEATURES) + tuple(CUSUM_NAMES)
HST_MIN_POINTS = 100
HST_MIN_SD = 0.01
L1_IDX = [L3_FEATURES.index(f) for f in FEATURES]


def _percentile(v: np.ndarray) -> np.ndarray:
    """Rank of each finite value among today's finite values, as (rank − 0.5) / n ∈ (0, 1); NaN stays NaN."""
    out = np.full(len(v), np.nan)
    ok = np.isfinite(v)
    n = int(ok.sum())
    if n:
        order = np.argsort(np.argsort(v[ok], kind="stable"), kind="stable")
        out[ok] = (order + 0.5) / n
    return out


def _robust_z(v: np.ndarray) -> np.ndarray:
    """(v − today's median) / (1.4826 · today's MAD), capped at ±Z_CAP; NaN stays NaN."""
    ok = np.isfinite(v)
    if ok.sum() < 3:
        return np.full(len(v), np.nan)
    med = np.median(v[ok])
    mad = 1.4826 * np.median(np.abs(v[ok] - med))
    if mad <= 0:
        return np.where(ok, 0.0, np.nan)
    return np.clip((v - med) / mad, -Z_CAP, Z_CAP)


_erfc = np.vectorize(math.erfc, otypes=[float])


def _tail_to_z(p: np.ndarray) -> np.ndarray:
    """z ≥ 0 with two-sided tail probability p (bisection on erfc; no SciPy)."""
    lo, hi = np.zeros_like(p), np.full_like(p, 40.0)
    for _ in range(60):
        mid = (lo + hi) / 2
        big = _erfc(mid / math.sqrt(2)) > p           # tail still larger than p → z must grow
        lo, hi = np.where(big, mid, lo), np.where(big, hi, mid)
    return (lo + hi) / 2


def specialist(x_l1: np.ndarray):
    """(z, index of the driving feature) per row from the observed L1 residuals; NaN where none observed."""
    a = np.abs(x_l1)
    n = np.isfinite(a).sum(axis=1)
    z = np.full(len(a), np.nan)
    drv = np.full(len(a), -1, dtype=np.int64)
    ok = n > 0
    if ok.any():
        amax = np.nanmax(np.where(np.isfinite(a[ok]), a[ok], -1.0), axis=1)
        drv[ok] = np.nanargmax(np.where(np.isfinite(a[ok]), a[ok], -1.0), axis=1)
        p = np.minimum(1.0, n[ok] * _erfc(amax / math.sqrt(2)))
        z[ok] = _tail_to_z(p)
    return z, drv


@dataclass
class AnomalyResult:
    day: date
    symbols: list
    hst: np.ndarray            # HST anomaly in [0, 1]
    hst_z: np.ndarray
    maha_z: np.ndarray
    anomaly_score: np.ndarray  # ranking score (see fusion); NaN = not scored
    attribution: np.ndarray    # (N, F3), rows sum to 1 where scored
    anomaly_z: np.ndarray = None  # z units: case threshold, quarantine, case volume
    winner: list = field(default_factory=list)   # "joint" | "specialist" | "" per row (default fusion)
    driver: list = field(default_factory=list)   # feature that drove the winning score


class AnomalyEngine:
    def __init__(self, seed: int = 7, quarantine_z: float = 3.0, fusion: str = DEFAULT_FUSION):
        if fusion not in FUSIONS:
            raise ValueError(f"fusion must be one of {FUSIONS}")
        self.fusion = fusion
        # HST needs every one of its features: the CM residuals only. CUSUM values go to Mahalanobis (masked per
        # row, warm-up per feature), so their warm-up can't switch HST off and on.
        self.core = CM_FEATURES
        self.ref: list = []          # empirical: [day][channel][bin] counts, newest last
        self.core_idx = [L3_FEATURES.index(f) for f in self.core]
        self.hst = HalfSpaceTrees(len(self.core), seed=seed)
        self.maha = PeerMahalanobis(len(L3_FEATURES))
        self.quarantine_z = quarantine_z
        self.hst_mean, self.hst_m2, self.hst_n = 0.0, 0.0, 0
        self.last_day: Optional[date] = None

    def _inputs(self, x):
        X = np.array(x, dtype=float, copy=True)
        if X.shape[1] < len(L3_FEATURES):                # callers passing only the L1 residuals: CUSUM missing
            X = np.hstack([X, np.full((len(X), len(L3_FEATURES) - X.shape[1]), np.nan)])
        if self.fusion not in ("coverage_robust_z", "empirical"):     # older configs: no CUSUM features
            X[:, [L3_FEATURES.index(f) for f in CUSUM_NAMES]] = np.nan
        return X

    def step(self, day: date, symbols: list, x: np.ndarray, groups: np.ndarray) -> AnomalyResult:
        if self.last_day is not None and day <= self.last_day:
            raise ValueError(f"Days must be fed in order: got {day} after {self.last_day}.")
        r = self._score(x, groups)
        self._learn(r["X"], r["groups"], r["h"], r["zc_joint"], r["ready"])
        if self.fusion == "empirical":
            self._add_reference(r["channels"])
        self.last_day = day
        return AnomalyResult(day, list(symbols), r["h"], r["hz"], r["mz"], r["score"], r["attr"], r["zc"],
                             r["winner"], r["driver"])

    def score_only(self, x: np.ndarray, groups: np.ndarray) -> np.ndarray:
        """anomaly_z with the current state, learning nothing (evaluation of stored days)."""
        return self._score(x, groups)["zc"]

    def _score(self, x, groups):
        X = self._inputs(x)
        groups = np.asarray(groups, dtype=np.int64)
        ready = np.isfinite(X).any(axis=1)
        Xc = X[:, self.core_idx]
        hst_ok = np.isfinite(Xc).all(axis=1)
        h = np.full(len(X), np.nan)
        if hst_ok.any():
            h[hst_ok] = self.hst.anomaly(Xc[hst_ok])
        # No HST z until its anomaly spread is known (else z explodes, quarantine blocks all learning
        # and the spread never grows); floor the spread for the same reason.
        sd = max(np.sqrt(self.hst_m2 / max(self.hst_n - 1, 1)), HST_MIN_SD)
        hz = (h - self.hst_mean) / sd if self.hst_n >= HST_MIN_POINTS else np.full(len(X), np.nan)
        mz, mattr, k_maha = self.maha.score(X, groups, with_k=True)
        observed = np.isfinite(X).sum(axis=1).astype(float)
        w_h = np.where(np.isfinite(hz), len(self.core_idx) / np.maximum(observed, 1), 0.0)
        w_m = np.where(np.isfinite(mz), k_maha / np.maximum(observed, 1), 0.0)
        wsum = w_h + w_m
        cw = lambda a, b: np.where((wsum > 0) & ready, (w_h * np.nan_to_num(a) + w_m * np.nan_to_num(b))
                                   / np.where(wsum > 0, wsum, 1), np.nan)
        zc = cw(hz, mz)
        winner, driver = [""] * len(X), [""] * len(X)
        attr = np.abs(mattr)
        need = (attr.sum(axis=1) <= 0) & hst_ok
        if need.any() and self.hst.windows:
            a = np.zeros((int(need.sum()), X.shape[1]))
            a[:, self.core_idx] = np.maximum(self.hst.attribution(Xc[need]), 0.0)
            attr[need] = a
        tot = attr.sum(axis=1, keepdims=True)
        attr = np.where(tot > 0, attr / np.where(tot > 0, tot, 1.0), 0.0)
        if self.fusion == "mean_z":
            stacked = np.vstack([hz, mz])
            n_ok = np.sum(~np.isnan(stacked), axis=0)
            with np.errstate(all="ignore"):
                score = np.where((n_ok > 0) & ready, np.nansum(stacked, axis=0) / np.maximum(n_ok, 1), np.nan)
            zc = score
        elif self.fusion == "coverage_percentile":
            score = cw(_percentile(hz), _percentile(mz))
        elif self.fusion == "empirical":
            ch = self._channels(zc, X)
            score, zc_e, win = self._empirical(ch)
            out_extra = {"channels": ch}
            for i in range(len(X)):
                if np.isfinite(score[i]):
                    c = CHANNELS[win[i]]
                    winner[i] = c
                    driver[i] = (L3_FEATURES[int(np.argmax(attr[i]))] if c == "joint" and attr[i].sum() > 0
                                 else ("" if c == "joint" else c))
            return {"h": h, "hz": hz, "mz": mz, "score": score, "attr": attr, "X": X, "groups": groups,
                    "ready": ready, "zc": zc_e, "zc_joint": zc, "winner": winner, "driver": driver, **out_extra}
        else:
            joint = cw(_robust_z(hz), _robust_z(mz))
            spec, drv = specialist(X[:, L1_IDX])
            score = np.fmax(joint, spec)
            zc = np.fmax(zc, spec)
            for i in range(len(X)):
                if not np.isfinite(score[i]):
                    continue
                if np.isfinite(spec[i]) and (not np.isfinite(joint[i]) or spec[i] > joint[i]):
                    winner[i], driver[i] = "specialist", FEATURES[drv[i]]
                else:
                    winner[i] = "joint"
                    driver[i] = L3_FEATURES[int(np.argmax(attr[i]))] if attr[i].sum() > 0 else ""
        return {"h": h, "hz": hz, "mz": mz, "score": score, "attr": attr, "X": X, "groups": groups,
                "ready": ready, "zc": zc, "zc_joint": zc, "winner": winner, "driver": driver}

    # ── empirical calibration ────────────────────────────────────────────────
    @staticmethod
    def _channels(zc, X) -> np.ndarray:
        """(N, 11) channel values in [0, 10]: joint z (upper tail), |z| of each L1 residual, each CUSUM value."""
        joint = np.clip(zc, 0.0, Z_CAP)
        feats = np.abs(X[:, L1_IDX])
        cus = np.clip(X[:, [L3_FEATURES.index(n) for n in CUSUM_NAMES]], 0.0, Z_CAP)
        return np.column_stack([joint, np.clip(feats, 0.0, Z_CAP), cus])

    def _bin(self, v):
        return np.clip(np.floor(np.nan_to_num(v) / EMP_BIN).astype(np.int64), 0, EMP_BINS - 1)

    def _empirical(self, ch: np.ndarray):
        """(score, z-equivalent, winning channel) from the reference histograms; NaN until a channel has MIN_REF."""
        N, C = ch.shape
        score = np.full(N, np.nan)
        zeq = np.full(N, np.nan)
        win = np.zeros(N, dtype=np.int64)
        if not self.ref:
            return score, zeq, win
        hist = np.sum(np.array(self.ref, dtype=np.int64), axis=0)              # (C, B) pooled
        tail = np.cumsum(hist[:, ::-1], axis=1)[:, ::-1]                       # count ≥ bin's left edge
        n = hist.sum(axis=1)
        usable = n >= MIN_REF
        p = np.full((N, C), np.nan)
        for c in range(C):
            if usable[c]:
                ok = np.isfinite(ch[:, c])
                p[ok, c] = (tail[c, self._bin(ch[ok, c])] + 1.0) / (n[c] + 1.0)
        m = np.isfinite(p).sum(axis=1)
        has = m > 0
        if has.any():
            pmin = np.nanmin(np.where(np.isfinite(p[has]), p[has], np.inf), axis=1)
            win[has] = np.nanargmin(np.where(np.isfinite(p[has]), p[has], np.inf), axis=1)
            cap = np.log10(n[win[has]] + 1.0)
            score[has] = np.clip(-np.log10(np.minimum(1.0, pmin * m[has])), 0.0, cap)
            zeq[has] = _tail_to_z(np.minimum(1.0, 2.0 * 10.0 ** (-score[has])))   # one-sided p → z
        return score, zeq, win

    def _add_reference(self, ch: np.ndarray) -> None:
        h = np.zeros((ch.shape[1], EMP_BINS), dtype=np.int64)
        for c in range(ch.shape[1]):
            v = ch[:, c][np.isfinite(ch[:, c])]
            if len(v):
                np.add.at(h[c], self._bin(v), 1)
        self.ref = (self.ref + [h.tolist()])[-REF_DAYS:]

    def _learn(self, X, groups, h, z, ready) -> None:
        """z = anomaly z (quarantine threshold in z units): clear anomalies don't shape "normal"."""
        w = np.where((np.nan_to_num(z, nan=0.0) > self.quarantine_z) | ~ready, 0.0, 1.0)
        core_ok = np.isfinite(X[:, self.core_idx]).all(axis=1) & (w > 0)
        self.hst.update(X[core_ok][:, self.core_idx])
        if (w > 0).any():
            self.maha.update(X[w > 0], groups[w > 0])
        hv = h[~np.isnan(h) & (w > 0)]
        if len(hv):                                            # running mean / M2 (batch-combined) of normal points
            nb, mb = len(hv), float(hv.mean())
            m2b = float(((hv - mb) ** 2).sum())
            n = self.hst_n + nb
            d = mb - self.hst_mean
            self.hst_mean += d * nb / n
            self.hst_m2 += m2b + d * d * self.hst_n * nb / n
            self.hst_n = n

    def state_dict(self) -> dict:
        return {"version": STATE_VERSION, "features": list(L3_FEATURES), "quarantine_z": self.quarantine_z,
                "fusion": self.fusion, "hst": self.hst.state_dict(), "maha": self.maha.state_dict(),
                "hst_stats": [self.hst_mean, self.hst_m2, self.hst_n], "ref": self.ref,
                "last_day": self.last_day.isoformat() if self.last_day else None}

    def load_state_dict(self, st: dict) -> None:
        if st.get("version") != STATE_VERSION or st.get("features") != list(L3_FEATURES):
            raise ValueError("Anomaly state was written by a different version / feature set.")
        fresh = AnomalyEngine(fusion=st["fusion"])
        self.__dict__.update(fresh.__dict__)
        self.quarantine_z = st["quarantine_z"]
        self.hst.load_state_dict(st["hst"])
        self.maha.load_state_dict(st["maha"])
        self.hst_mean, self.hst_m2, self.hst_n = st["hst_stats"]
        self.ref = [list(map(list, d)) for d in st.get("ref", [])]
        self.last_day = date.fromisoformat(st["last_day"]) if st["last_day"] else None
