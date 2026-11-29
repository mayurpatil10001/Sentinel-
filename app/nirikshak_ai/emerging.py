"""
Emerging-pattern discovery (architecture Phase H). Pure NumPy.

Each week, the cases that scored high on L3 anomaly but matched NO L2 detector are clustered by their L1
peer-residual vectors with online (leader) k-means: a vector joins the nearest cluster within `radius`
(RMS distance over the residual features both have, at least `min_dims` of them) and moves its centroid;
otherwise it starts a new cluster. A cluster with members in >= min_weeks different weeks and >= min_members
members becomes a CANDIDATE pattern. Only a human can name and promote it (or dismiss it); a promoted
pattern then flags new matching instrument-days. This is how the system adapts to manipulation styles
nobody wrote a rule for — it never names or promotes anything by itself.
"""
from __future__ import annotations

import numpy as np

from app.nirikshak_ai.normality.features import FEATURES as L1_FEATURES

DIMS = tuple(f"{f}_pz" for f in L1_FEATURES)
MAX_MEMBERS = 200


def _l(a) -> list:
    """JSON-safe: missing dims as None (NumPy reads None back as NaN)."""
    return [None if not np.isfinite(x) else float(x) for x in np.asarray(a, dtype=float)]


class EmergingPatterns:
    def __init__(self, cfg: dict):
        self.radius = float(cfg.get("radius", 2.5))
        self.min_weeks = int(cfg.get("min_weeks", 3))
        self.min_members = int(cfg.get("min_members", 5))
        self.min_dims = int(cfg.get("min_dims", 3))
        self.max_clusters = int(cfg.get("max_clusters", 50))
        self.clusters: list = []
        self.next_id = 1

    def _dist(self, v: np.ndarray, c: dict):
        mu = np.array(c["centroid"], dtype=float)
        ok = np.isfinite(v) & np.isfinite(mu)
        if ok.sum() < self.min_dims:
            return None
        return float(np.sqrt(np.mean((v[ok] - mu[ok]) ** 2)))

    def nearest(self, v, statuses=("tracking", "candidate", "promoted")):
        v = np.asarray(v, dtype=float)
        best = None
        for c in self.clusters:
            if c["status"] not in statuses:
                continue
            d = self._dist(v, c)
            if d is not None and d <= self.radius and (best is None or d < best[1]):
                best = (c, d)
        return best

    def add_week(self, week: str, items: list) -> list:
        """items: [(day iso, symbol, vector aligned with DIMS)]. Returns candidate events."""
        touched = set()
        for day, sym, vec in items:
            v = np.asarray([np.nan if x is None else x for x in vec], dtype=float)
            if np.isfinite(v).sum() < self.min_dims:
                continue
            hit = self.nearest(v, ("tracking", "candidate", "promoted", "dismissed"))
            if hit is None:
                if len(self.clusters) >= self.max_clusters:
                    continue
                c = {"id": self.next_id, "centroid": _l(v),
                     "dim_n": np.isfinite(v).astype(int).tolist(), "weeks": [], "members": [],
                     "n": 0, "status": "tracking", "name": None}
                self.next_id += 1
                self.clusters.append(c)
            else:
                c = hit[0]
                mu, dn = np.array(c["centroid"], dtype=float), np.array(c["dim_n"], dtype=float)
                ok = np.isfinite(v)
                dn = dn + ok
                mu = np.where(ok & ~np.isfinite(mu), v, mu)
                upd = ok & np.isfinite(mu)
                mu[upd] = mu[upd] + (v[upd] - mu[upd]) / dn[upd]
                c["centroid"], c["dim_n"] = _l(mu), dn.astype(int).tolist()
            c["n"] += 1
            c["members"] = (c["members"] + [[day, sym]])[-MAX_MEMBERS:]
            touched.add(c["id"])
        events = []
        for c in self.clusters:
            if c["id"] in touched and week not in c["weeks"]:
                c["weeks"].append(week)
            if c["status"] == "tracking" and len(c["weeks"]) >= self.min_weeks and c["n"] >= self.min_members:
                c["status"] = "candidate"
                events.append({"event_type": "pattern_candidate", "cluster": c["id"], "weeks": list(c["weeks"]),
                               "members": c["n"]})
        return events

    def profile(self, c: dict) -> dict:
        return {d: (None if not np.isfinite(m) else round(float(m), 3)) for d, m in zip(DIMS, c["centroid"])}

    def get(self, cid: int) -> dict:
        c = next((c for c in self.clusters if c["id"] == cid), None)
        if c is None:
            raise KeyError(f"no emerging cluster {cid}")
        return c

    def promote(self, cid: int, name: str) -> dict:
        c = self.get(cid)
        if c["status"] != "candidate":
            raise ValueError("only a candidate pattern can be promoted")
        c["status"], c["name"] = "promoted", name
        return c

    def dismiss(self, cid: int) -> dict:
        c = self.get(cid)
        if c["status"] not in ("candidate", "tracking"):
            raise ValueError("only a tracking or candidate cluster can be dismissed")
        c["status"] = "dismissed"           # stays as a sink so the same profile doesn't come back as new
        return c

    def state_dict(self) -> dict:
        return {"radius": self.radius, "min_weeks": self.min_weeks, "min_members": self.min_members,
                "min_dims": self.min_dims, "max_clusters": self.max_clusters, "next_id": self.next_id,
                "clusters": [dict(c) for c in self.clusters]}

    def load_state_dict(self, d: dict) -> None:
        for k in ("radius", "min_weeks", "min_members", "min_dims", "max_clusters", "next_id"):
            setattr(self, k, d[k])
        self.clusters = [dict(c) for c in d["clusters"]]
