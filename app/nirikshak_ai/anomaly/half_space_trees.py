"""
Streaming Half-Space Trees (Tan, Ting & Liu, IJCAI 2011), NumPy, from scratch.

An online isolation-forest-style detector. Each tree halves randomly chosen
dimensions of a randomly perturbed work space to a fixed depth. Every node
counts how many points of the REFERENCE window fell in it (r) and of the
LATEST window (l). A point's score is the mass r of the first node on its
path whose mass is below `size_limit` (or the leaf), times 2^depth: dense
regions score high, isolated points low. After every `window` points the
latest masses become the reference (r ← l, l ← 0): the model keeps learning
without ever retraining from scratch.

anomaly(x) = 1 − score / (trees × window × 2^depth) ∈ [0, 1], higher = more anomalous.
Inputs are L1 residual z-scores, mapped to [0, 1] by a logistic squash (clipped
at ±clip), so there is no data-dependent fitting step.
"""
from __future__ import annotations

import numpy as np


class HalfSpaceTrees:
    def __init__(self, n_features: int, n_trees: int = 25, depth: int = 10, window: int = 250,
                 size_limit: float = 0.1, clip: float = 12.0, seed: int = 7):
        self.n_features, self.n_trees, self.depth, self.window = n_features, n_trees, depth, window
        self.size_limit = max(1.0, size_limit * window)
        self.clip, self.seed = clip, seed
        rng = np.random.default_rng(seed)
        n_nodes = 2 ** (depth + 1) - 1
        self.dim = np.zeros((n_trees, n_nodes), dtype=np.int64)
        self.split = np.zeros((n_trees, n_nodes))
        for t in range(n_trees):
            s = rng.random(n_features)                       # random perturbation of the work space
            span = 2 * np.maximum(s, 1 - s)
            lo, hi = s - span, s + span
            self._build(t, 0, lo.copy(), hi.copy(), rng)
        self.r = np.zeros((n_trees, n_nodes))
        self.l = np.zeros((n_trees, n_nodes))
        self.seen = 0            # points in the current latest window
        self.windows = 0         # completed windows (reference is valid once ≥ 1)

    def _build(self, t, node, lo, hi, rng):
        if node >= self.dim.shape[1] // 2:                   # leaf level
            return
        q = int(rng.integers(self.n_features))
        mid = (lo[q] + hi[q]) / 2.0
        self.dim[t, node], self.split[t, node] = q, mid
        hi_left, lo_right = hi.copy(), lo.copy()
        hi_left[q] = mid
        lo_right[q] = mid
        self._build(t, 2 * node + 1, lo, hi_left, rng)
        self._build(t, 2 * node + 2, lo_right, hi, rng)

    def _unit(self, X: np.ndarray) -> np.ndarray:
        # Logistic squash: N(0,1) residuals spread over ~[0.12, 0.88] instead of a sliver of a linear
        # [-clip, clip] range (where most splits never separate the data and every point reaches a leaf).
        X = np.clip(np.nan_to_num(np.asarray(X, dtype=float), nan=0.0), -self.clip, self.clip)
        return 1.0 / (1.0 + np.exp(-X))

    def _paths(self, U: np.ndarray) -> np.ndarray:
        """(trees, points, depth+1) node index at each level."""
        n = len(U)
        paths = np.zeros((self.n_trees, n, self.depth + 1), dtype=np.int64)
        rows = np.arange(n)
        for t in range(self.n_trees):
            node = np.zeros(n, dtype=np.int64)
            for d in range(self.depth):
                go_right = U[rows, self.dim[t, node]] > self.split[t, node]
                node = 2 * node + 1 + go_right
                paths[t, :, d + 1] = node
        return paths

    def score_raw(self, X: np.ndarray) -> np.ndarray:
        """Mass score per point (higher = more normal). Uses the reference masses only."""
        U = self._unit(X)
        paths = self._paths(U)
        total = np.zeros(len(U))
        levels = np.arange(self.depth + 1)
        for t in range(self.n_trees):
            mass = self.r[t][paths[t]]                                   # (points, depth+1)
            stop = (mass < self.size_limit) | (levels == self.depth)
            first = np.argmax(stop, axis=1)
            total += mass[np.arange(len(U)), first] * (2.0 ** first)
        return total

    def anomaly(self, X: np.ndarray) -> np.ndarray:
        """1 − score / max_score ∈ [0, 1]; NaN until one reference window exists.
        max_score = trees × window × 2^depth (a whole window reaching one leaf in every tree)."""
        if self.windows == 0:
            return np.full(len(X), np.nan)
        return np.clip(1.0 - self.score_raw(X) / (self.n_trees * self.window * 2.0 ** self.depth), 0.0, 1.0)

    def update(self, X: np.ndarray) -> None:
        """Add points to the latest window, rolling windows as they fill (streaming, no retraining)."""
        U = self._unit(X)
        start = 0
        while start < len(U):
            take = min(self.window - self.seen, len(U) - start)
            chunk = U[start:start + take]
            paths = self._paths(chunk)
            for t in range(self.n_trees):
                np.add.at(self.l[t], paths[t].ravel(), 1.0)
            self.seen += take
            start += take
            if self.seen >= self.window:
                self.r, self.l = self.l, np.zeros_like(self.l)
                self.seen = 0
                self.windows += 1

    def attribution(self, X: np.ndarray, center: float = 0.0) -> np.ndarray:
        """(points, features): anomaly drop when that feature is set to `center` (0 = typical residual)."""
        base = self.anomaly(X)
        out = np.zeros((len(X), self.n_features))
        for f in range(self.n_features):
            Xf = np.array(X, dtype=float, copy=True)
            Xf[:, f] = center
            out[:, f] = base - self.anomaly(Xf)
        return out

    def state_dict(self) -> dict:
        return {"n_features": self.n_features, "n_trees": self.n_trees, "depth": self.depth, "window": self.window,
                "size_limit": self.size_limit, "clip": self.clip, "seed": self.seed, "seen": self.seen,
                "windows": self.windows, "r": self.r.tolist(), "l": self.l.tolist()}

    def load_state_dict(self, st: dict) -> None:
        # Tree structure is regenerated from the seed (deterministic), only the masses are stored.
        fresh = HalfSpaceTrees(st["n_features"], st["n_trees"], st["depth"], st["window"], 0.1, st["clip"], st["seed"])
        self.__dict__.update(fresh.__dict__)
        self.size_limit, self.seen, self.windows = st["size_limit"], st["seen"], st["windows"]
        self.r, self.l = np.array(st["r"]), np.array(st["l"])
