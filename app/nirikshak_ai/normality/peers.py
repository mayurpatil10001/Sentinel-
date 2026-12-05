"""
Peer groups: instruments that move together, from the rolling `window`-day
return correlation, clustered with an incremental k-medoids (from scratch).

Every `recluster_every` days, within each sector (sectors with fewer than
`min_size` eligible stocks are pooled), k = n / `min_size` medoids start from
the previous medoids still there plus farthest points; assign / best-medoid
steps alternate until stable. Assignment is capacitated, so no group exceeds
`max_size`, and groups under `min_size` are dissolved into the nearest ones:
groups stay between `min_size` and `max_size` members. (Plain k-medoids on
correlation put most weakly correlated small stocks into one group of 1,500+.)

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
                 min_peers: int = 5, seed: int = 7, max_iter: int = 10, min_size: int = 20, max_size: int = 80):
        # k is kept for saved states; group sizes now come from min_size / max_size
        self.k, self.window, self.min_history = k, window, min_history
        self.min_size, self.max_size = min_size, max_size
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

    @staticmethod
    def _assign(D: np.ndarray, med: list, cap: int) -> np.ndarray:
        """Each point to its nearest medoid with room left (closest pairs first); medoids keep themselves."""
        out, room = np.full(len(D), -1), np.full(len(med), cap)
        for c, m in enumerate(med):
            out[m], room[c] = c, cap - 1
        for flat in np.argsort(D[:, med], axis=None, kind="stable"):
            p, c = divmod(int(flat), len(med))
            if out[p] < 0 and room[c] > 0:
                out[p], room[c] = c, room[c] - 1
        return out

    def _kmedoids(self, D: np.ndarray, start: list, rng) -> tuple[np.ndarray, list]:
        n = len(D)
        k = max(1, n // self.min_size)
        med = list(dict.fromkeys(start))[:k] or [int(rng.integers(n))]
        while len(med) < k:                                   # farthest point from the chosen medoids
            far = D[:, med].min(axis=1)
            far[med] = -1.0
            if far.max() <= 0:
                break
            med.append(int(np.argmax(far)))
        k = len(med)
        cap = max(self.max_size, -(-n // k))
        for _ in range(self.max_iter):
            assign = self._assign(D, med, cap)
            new = [int(np.where(assign == c)[0][np.argmin(D[np.ix_(assign == c, assign == c)].sum(axis=1))]) for c in range(k)]
            if new == med:
                break
            med = new
        assign = self._assign(D, med, cap)
        small = [c for c in range(k) if np.sum(assign == c) < self.min_size]
        if small and len(small) < k:                          # dissolve small groups into the nearest others
            keep = [m for c, m in enumerate(med) if c not in small]
            med, assign = keep, self._assign(D, keep, max(cap, -(-n // len(keep))))
        return assign, med

    def recluster(self) -> None:
        self.last_cluster_day = self.days
        have = np.sum(~np.isnan(self.returns), axis=1)
        rows = np.where(have >= int(0.8 * min(self.days, self.window)))[0]
        self.group[:] = -1
        previous = {self._index[s] for s in self.medoids if s in self._index}
        self.medoids = []
        if len(rows) < 2 * self.min_peers:
            return
        D = self._distance(rows)
        secs = [self.sector[r] for r in rows]
        count = {s: secs.count(s) for s in set(secs)}
        bucket = [s if s is not None and count[s] >= self.min_size else None for s in secs]   # small sectors pooled
        rng, next_id = np.random.default_rng(self.seed + self.days), 0
        for b in sorted(set(bucket), key=lambda s: (s is not None, str(s))):
            idx = np.array([i for i, x in enumerate(bucket) if x == b])
            sub = D[np.ix_(idx, idx)]
            assign, med = self._kmedoids(sub, [p for p, i in enumerate(idx) if rows[i] in previous], rng)
            self.group[rows[idx]] = assign + next_id
            next_id += len(med)
            self.medoids += [self.symbols[rows[idx[m]]] for m in med]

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
