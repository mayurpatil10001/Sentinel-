"""
Peer groups: instruments that move together, from the rolling `window`-day
return correlation, clustered with an incremental k-medoids (from scratch).

Incremental: every `recluster_every` days the clustering restarts from the
previous medoids (those still eligible), adds farthest-point medoids if
needed, then alternates assign / best-medoid steps until stable. Optional
sector labels narrow a group to the same sector when enough peers remain.

Peer residual of feature f = own z − median z of the group today, so a
market-wide move (budget day, global sell-off) doesn't flag every stock.
Instruments without enough history are compared with the whole market.
"""
from __future__ import annotations

import warnings

import numpy as np


def _nanmedian(a, axis=None):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        return np.nanmedian(a, axis=axis)


class PeerGroups:
    def __init__(self, k: int = 20, window: int = 60, min_history: int = 40, recluster_every: int = 5,
                 min_peers: int = 5, seed: int = 7, max_iter: int = 10):
        self.k, self.window, self.min_history = k, window, min_history
        self.recluster_every, self.min_peers, self.seed, self.max_iter = recluster_every, min_peers, seed, max_iter
        self.symbols: list[str] = []
        self._index: dict[str, int] = {}
        self.returns = np.full((0, window), np.nan)
        self.group = np.zeros(0, dtype=np.int64) - 1      # -1 = no group yet (whole market)
        self.sector: list = []
        self.medoids: list[str] = []
        self.days = 0
        self.last_cluster_day = -10 ** 9

    def ensure(self, symbols, sectors=None) -> np.ndarray:
        for i, s in enumerate(symbols):
            if s not in self._index:
                self._index[s] = len(self.symbols)
                self.symbols.append(s)
                self.sector.append(None)
                self.returns = np.vstack([self.returns, np.full((1, self.window), np.nan)])
                self.group = np.append(self.group, -1)
            if sectors is not None and sectors[i]:
                self.sector[self._index[s]] = sectors[i]
        return np.array([self._index[s] for s in symbols], dtype=np.int64)

    # ── residuals ────────────────────────────────────────────────────────────
    def residuals(self, idx: np.ndarray, z: np.ndarray) -> np.ndarray:
        """z minus the group's median z today (rows align with idx)."""
        out = np.full_like(z, np.nan)
        market = _nanmedian(z, axis=0) if len(z) else np.zeros(z.shape[1])
        groups = self.group[idx]
        secs = [self.sector[i] for i in idx]
        for g in np.unique(groups):
            rows = np.where(groups == g)[0]
            if g < 0 or len(rows) < self.min_peers:
                out[rows] = z[rows] - market
                continue
            by_sec: dict = {}
            for r in rows:
                by_sec.setdefault(secs[r], []).append(r)
            group_med = _nanmedian(z[rows], axis=0)
            for sec, members in by_sec.items():
                members = np.array(members)
                use_sector = sec is not None and len(members) >= self.min_peers
                med = _nanmedian(z[members], axis=0) if use_sector else group_med
                out[members] = z[members] - med
        return out

    def peers_of(self, symbol: str, limit: int = 20) -> list[str]:
        i = self._index.get(symbol)
        if i is None or self.group[i] < 0:
            return []
        same = [self.symbols[j] for j in np.where(self.group == self.group[i])[0] if j != i]
        return same[:limit]

    # ── learning ─────────────────────────────────────────────────────────────
    def update(self, idx: np.ndarray, log_returns: np.ndarray) -> None:
        col = self.days % self.window
        self.returns[:, col] = np.nan
        self.returns[idx, col] = log_returns
        self.days += 1
        if self.days >= self.min_history and self.days - self.last_cluster_day >= self.recluster_every:
            self.recluster()

    def _distance(self, rows: np.ndarray) -> np.ndarray:
        R = self.returns[rows]
        mean = np.nanmean(R, axis=1, keepdims=True)
        R = np.where(np.isnan(R), mean, R) - mean
        norm = np.linalg.norm(R, axis=1, keepdims=True)
        R = R / np.where(norm > 0, norm, 1.0)
        return np.clip(1.0 - R @ R.T, 0.0, 2.0)

    def recluster(self) -> None:
        self.last_cluster_day = self.days
        have = np.sum(~np.isnan(self.returns), axis=1)
        rows = np.where(have >= int(0.8 * min(self.days, self.window)))[0]
        self.group[:] = -1
        k = min(self.k, len(rows) // self.min_peers)
        if k < 2:
            self.medoids = []
            return
        D = self._distance(rows)
        pos = {r: p for p, r in enumerate(rows)}
        med = [pos[self._index[s]] for s in self.medoids if s in self._index and self._index[s] in pos][:k]
        rng = np.random.default_rng(self.seed + self.days)
        if not med:
            med = [int(rng.integers(len(rows)))]
        while len(med) < k:                                   # farthest point from the chosen medoids
            med.append(int(np.argmax(D[:, med].min(axis=1))))
        for _ in range(self.max_iter):
            assign = np.argmin(D[:, med], axis=1)
            new = []
            for c in range(k):
                members = np.where(assign == c)[0]
                if len(members) == 0:
                    new.append(med[c])
                    continue
                new.append(int(members[np.argmin(D[np.ix_(members, members)].sum(axis=1))]))
            if new == med:
                break
            med = new
        assign = np.argmin(D[:, med], axis=1)
        self.group[rows] = assign
        self.medoids = [self.symbols[rows[m]] for m in med]

    def state_dict(self) -> dict:
        return {"k": self.k, "window": self.window, "min_history": self.min_history,
                "recluster_every": self.recluster_every, "min_peers": self.min_peers, "seed": self.seed,
                "max_iter": self.max_iter, "symbols": self.symbols, "returns": self.returns.tolist(),
                "group": self.group.tolist(), "sector": self.sector, "medoids": self.medoids,
                "days": self.days, "last_cluster_day": self.last_cluster_day}

    def load_state_dict(self, st: dict) -> None:
        for k in ("k", "window", "min_history", "recluster_every", "min_peers", "seed", "max_iter", "days",
                  "last_cluster_day"):
            setattr(self, k, st[k])
        self.symbols = list(st["symbols"])
        self._index = {s: i for i, s in enumerate(self.symbols)}
        self.returns = np.array(st["returns"], dtype=float).reshape(-1, self.window)
        self.group = np.array(st["group"], dtype=np.int64)
        self.sector = list(st["sector"])
        self.medoids = list(st["medoids"])
