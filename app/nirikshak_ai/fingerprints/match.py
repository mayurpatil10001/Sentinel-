"""
How closely two fingerprints match. Four parts, each a similarity in [0, 1] or None when one side has no data:

  shape      multivariate DTW of the daily sequences (40 steps, 10% Sakoe-Chiba band), LB_Keogh prunes hopeless ones
  profile    cosine of the stocks' traits, each trait ranked against the whole market on its own day (-1 … 1)
  rotation   edit distance between the rhythms in which the same entities moved from stock to stock
  entities   weighted Jaccard of the disclosed entities; everyday traders count little

A stock's unfinished sequence is compared with the opening part of each case, so a case can match before it is complete.
"""
from __future__ import annotations

from typing import Optional

import numpy as np

STEPS, BAND, EVERYDAY = 40, 4, 0.1
STRETCH = (0.67, 1.0, 1.5)               # the opening part of a case compared with d days of a stock: d × these, in days
PARTS = ("shape", "profile", "rotation", "entities")
WEIGHTS = {"shape": 0.5, "profile": 0.15, "rotation": 0.1, "entities": 0.25}
NOISE = 1.5                              # distance between unrelated sequences (measured on noise: 1.46 to 1.7)
BATCH = 64


def resample(seq) -> np.ndarray:
    """Days × channels → 40 steps, every channel with mean 0 and deviation 1 (a constant channel stays 0)."""
    seq = np.nan_to_num(np.asarray(seq, dtype=float))
    at = np.linspace(0, len(seq) - 1, STEPS)
    out = np.column_stack([np.interp(at, np.arange(len(seq)), c) for c in seq.T])
    out -= out.mean(axis=0)
    std = out.std(axis=0)
    return np.where(std > 1e-6, out / np.where(std > 1e-6, std, 1), 0.0)


def _used(q: np.ndarray, refs: np.ndarray) -> np.ndarray:
    """Channels that move on either side, per reference; flat ones say nothing."""
    return np.maximum((np.abs(q).sum(axis=0) + np.abs(refs).sum(axis=1) > 0).sum(axis=1), 1)


def dtw(q: np.ndarray, refs: np.ndarray) -> np.ndarray:
    """Squared DTW distance per step and moving channel between q (T, C) and every reference (N, T, C)."""
    n, t = len(refs), q.shape[0]
    prev = np.full((t + 1, n), np.inf)
    prev[0] = 0.0
    for i in range(1, t + 1):
        cur = np.full((t + 1, n), np.inf)
        for j in range(max(1, i - BAND), min(t, i + BAND) + 1):
            cost = ((refs[:, j - 1] - q[i - 1]) ** 2).sum(axis=1)
            cur[j] = cost + np.minimum(np.minimum(prev[j], cur[j - 1]), prev[j - 1])
        prev = cur
    return prev[t] / (t * _used(q, refs))


def lb_keogh(q: np.ndarray, refs: np.ndarray) -> np.ndarray:
    """A quick lower bound of dtw()."""
    t = q.shape[0]
    lo = np.array([q[max(0, i - BAND):i + BAND + 1].min(axis=0) for i in range(t)])
    hi = np.array([q[max(0, i - BAND):i + BAND + 1].max(axis=0) for i in range(t)])
    out = np.maximum(refs - hi, 0) + np.maximum(lo - refs, 0)
    return (out ** 2).sum(axis=(1, 2)) / (t * _used(q, refs))


def likeness(distance) -> np.ndarray:
    return np.clip(1.0 - np.asarray(distance) / NOISE, 0.0, 1.0)


def profile(a: dict, b: dict) -> Optional[float]:
    both = sorted(k for k in a if a[k] is not None and b.get(k) is not None)
    if len(both) < 2:
        return None
    x, y = (np.array([d[k] for k in both], dtype=float) for d in (a, b))
    norm = np.linalg.norm(x) * np.linalg.norm(y)
    return float(np.clip(x @ y / norm, 0, 1)) if norm > 0 else None


def rotation(a: list, b: list) -> Optional[float]:
    if not a or not b:
        return None
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return 1.0 - row[-1] / max(len(a), len(b))


def entities(a: set, b: set, everyday: set) -> Optional[float]:
    if not a or not b:
        return None
    weight = lambda s: sum(EVERYDAY if e in everyday else 1.0 for e in s)
    return weight(a & b) / weight(a | b)


def combine(parts: dict, weights: dict) -> float:
    """Weighted mean over the parts both sides have data for."""
    have = [p for p in PARTS if parts.get(p) is not None]
    total = sum(weights[p] for p in have)
    return sum(weights[p] * parts[p] for p in have) / total if total > 0 else 0.0


def top_matches(stock: dict, cases: list[dict], everyday: set, weights: dict, n: int = 3) -> list[dict]:
    """
    The n cases a stock resembles most. A stock or case is {"seq": days × channels, "profile", "rotation", "entities"};
    each result adds the parts and how many days of the case were matched.
    """
    days = len(stock["seq"])
    q, refs, owner, length = resample(stock["seq"]), [], [], []
    other = [{"profile": profile(stock["profile"], c["profile"]), "rotation": rotation(stock["rotation"], c["rotation"]),
              "entities": entities(stock["entities"], c["entities"], everyday)} for c in cases]
    for i, c in enumerate(cases):
        for d in sorted({min(len(c["seq"]), round(days * s)) for s in STRETCH}):
            if d >= days * STRETCH[0] - 1:                          # a much shorter case is not the same story
                refs.append(resample(c["seq"][:d]))
                owner.append(i)
                length.append(d)
    if not refs:
        return []
    refs = np.array(refs)
    best = lambda shape: np.array([combine({**other[i], "shape": float(s)}, weights) for i, s in zip(owner, shape)])
    bound = best(likeness(lb_keogh(q, refs)))
    found: dict[int, dict] = {}
    order = np.argsort(-bound, kind="stable")
    for k in range(0, len(order), BATCH):
        part = order[k:k + BATCH]
        worst = sorted((f["similarity"] for f in found.values()), reverse=True)[n - 1:n]
        if worst and bound[part[0]] <= worst[0]:
            break                                                   # no later case can enter the top n
        for j, s in zip(part, likeness(dtw(q, refs[part]))):
            i, parts = owner[j], {**other[owner[j]], "shape": float(s)}
            score = combine(parts, weights)
            if i not in found or score > found[i]["similarity"]:
                found[i] = {"case": i, "similarity": score, "parts": parts, "days": length[j]}
    return sorted(found.values(), key=lambda f: (-f["similarity"], f["case"]))[:n]
