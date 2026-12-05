"""
Clusters of connected entities, and how close each stock is to them. NumPy only, same input → same output.

An edge is a dict {entity, hub, type, day, side}: an entity linked by a disclosure to a hub, "S:<symbol>" (a stock) or
"O:<ref>" (a SEBI order). Two entities are connected when they share an order or at least MIN_SHARED stocks; two
promoters of the same company are not evidence. Clusters are found by seeded label propagation and scored with the L3
percentile across all clusters. Everyday traders keep EVERYDAY_WEIGHT of a normal member's weight everywhere.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

import numpy as np

from app.nirikshak_ai.anomaly.engine import _percentile

FEATURES = ("size", "density", "stocks", "synchronicity", "illiquid_share", "counterparty_share", "sebi_members")
LABELS = {"size": "many members", "density": "closely connected", "stocks": "many shared stocks",
          "synchronicity": "trading at the same time", "illiquid_share": "illiquid stocks",
          "counterparty_share": "taking opposite sides on the same day", "sebi_members": "named in SEBI orders"}
ORDER = "named_together_in_sebi_order"
TYPE_WEIGHT = {"traded_in": 1.0, "co_holder": 0.5, "promoter_of": 1.0, ORDER: 3.0}
EVERYDAY_WEIGHT = 0.1
DEFAULTS = {"window_days": 365, "half_life_days": 180, "max_entities_per_stock": 60, "sync_days": 10, "min_cluster": 3,
            "seed": 7, "top_share": 0.1, "maker_min_stocks": 4, "maker_max_spread": 0.005}
MARKET_MAKERS = "probably market makers (trader list incomplete)"
MIN_SHARED = 2


def _hubs(edges: list, as_of: date, everyday: set, cfg: dict) -> dict:
    """{hub: {entity: {"w", "days", "buy", "sell", "promoter"}}}, without stocks that link too many entities to mean much."""
    hubs = defaultdict(dict)
    for e in edges:
        age = (as_of - e["day"]).days
        if not 0 <= age <= cfg["window_days"]:
            continue
        w = TYPE_WEIGHT[e["type"]] * 0.5 ** (age / cfg["half_life_days"]) * (EVERYDAY_WEIGHT if e["entity"] in everyday else 1)
        x = hubs[e["hub"]].setdefault(e["entity"], {"w": 0.0, "days": set(), "buy": set(), "sell": set(), "promoter": True})
        x["w"] = max(x["w"], w)
        x["promoter"] &= e["type"] == "promoter_of"
        if e["type"] == "traded_in":
            x["days"].add(e["day"].toordinal())
            for side in ("buy", "sell"):
                if e["side"] in (side.upper(), "BOTH"):
                    x[side].add(e["day"].toordinal())
    return {h: m for h, m in hubs.items()
            if h.startswith("O:") or sum(e not in everyday for e in m) <= cfg["max_entities_per_stock"]}


def _pairs(hubs: dict) -> dict:
    """{(a, b): {"w", "stocks", "orders", "met": opposite sides on the same day}} for connected entities."""
    out = defaultdict(lambda: {"w": 0.0, "stocks": [], "orders": 0, "met": 0})
    for hub in sorted(hubs):
        members = sorted(hubs[hub].items())
        for i, (a, x) in enumerate(members):
            for b, y in members[i + 1:]:
                if x["promoter"] and y["promoter"]:
                    continue
                p = out[(a, b)]
                p["w"] += min(x["w"], y["w"])
                if hub.startswith("O:"):
                    p["orders"] += 1
                else:
                    p["stocks"].append(hub[2:])
                    if x["buy"] & y["sell"] or x["sell"] & y["buy"]:
                        p["met"] += 1
                        p["w"] += min(x["w"], y["w"])
    return {k: p for k, p in out.items() if p["orders"] or len(p["stocks"]) >= MIN_SHARED}


def _communities(pairs: dict, seed: int) -> list[list]:
    near = defaultdict(list)
    for (a, b), p in sorted(pairs.items()):
        near[a].append((b, p["w"]))
        near[b].append((a, p["w"]))
    nodes, label = sorted(near), {n: n for n in near}
    rng = np.random.default_rng(seed)
    for _ in range(30):
        changed = False
        for i in rng.permutation(len(nodes)):
            votes = defaultdict(float)
            for m, w in near[nodes[i]]:
                votes[label[m]] += w
            new = min(votes, key=lambda l: (-round(votes[l], 9), l))
            changed |= new != label[nodes[i]]
            label[nodes[i]] = new
        if not changed:
            break
    groups = defaultdict(list)
    for n in nodes:
        groups[label[n]].append(n)
    return [groups[l] for l in sorted(groups)]


def _in_step(x: dict, y: dict, days: int) -> bool:
    """Both entered and left the stock within `days` of each other."""
    return bool(x["days"] and y["days"]) and abs(min(x["days"]) - min(y["days"])) <= days and abs(max(x["days"]) - max(y["days"])) <= days


def find(edges: list, as_of: date, illiquid=frozenset(), everyday=frozenset(), cfg: dict | None = None) -> list[dict]:
    """Clusters in these edges (not yet scored): members, shared stocks and features."""
    cfg = {**DEFAULTS, **(cfg or {})}
    hubs = _hubs(edges, as_of, everyday, cfg)
    pairs = _pairs(hubs)
    named = {e for h, m in hubs.items() if h.startswith("O:") for e in m}
    weight = lambda e: EVERYDAY_WEIGHT if e in everyday else 1.0
    out = []
    for members in _communities(pairs, cfg["seed"]):
        if len(members) < cfg["min_cluster"]:
            continue
        inside = {k: p for k, p in pairs.items() if k[0] in members and k[1] in members}
        both = lambda k: weight(k[0]) * weight(k[1])
        stocks = {s: max(both(k) for k, p in inside.items() if s in p["stocks"]) for s in sorted({s for p in inside.values() for s in p["stocks"]})}
        meetings = [(both(k), _in_step(hubs["S:" + s][k[0]], hubs["S:" + s][k[1]], cfg["sync_days"]))
                    for k, p in inside.items() for s in p["stocks"]]
        n = len(members)
        trust = sum(weight(e) for e in members) / n
        out.append({"members": members, "stock_names": list(stocks), "last_day": max(e["day"] for e in edges if e["entity"] in members),
                    "size": sum(weight(e) for e in members),
                    "density": sum(both(k) for k in inside) / (n * (n - 1) / 2),
                    "stocks": sum(stocks.values()),
                    "synchronicity": sum(w * hit for w, hit in meetings) / max(len(meetings), 1),
                    "illiquid_share": trust * sum(s in illiquid for s in stocks) / max(len(stocks), 1),
                    "counterparty_share": sum(both(k) * p["met"] for k, p in inside.items()) / max(len(meetings), 1),
                    "sebi_members": float(sum(e in named for e in members))})
    return out


def market_makers(deals: list[dict], normalise, cfg: dict | None = None) -> set:
    """
    Clients who bought and sold the same stock on the same day at average prices within `maker_max_spread` of each other,
    in at least `maker_min_stocks` stocks: how market makers look while there are too few days for the everyday-trader list.
    """
    cfg = {**DEFAULTS, **(cfg or {})}
    legs = defaultdict(lambda: {"BUY": [0.0, 0.0], "SELL": [0.0, 0.0]})
    for d in deals:
        side = str(d["side"]).upper()
        if side in ("BUY", "SELL") and d.get("quantity") and d.get("price"):
            x = legs[(normalise(d["client_name"]), d["symbol"], d["day"])][side]
            x[0], x[1] = x[0] + float(d["quantity"]), x[1] + float(d["quantity"]) * float(d["price"])
    tight = defaultdict(set)
    for (client, symbol, _day), q in legs.items():
        if q["BUY"][0] and q["SELL"][0]:
            buy, sell = q["BUY"][1] / q["BUY"][0], q["SELL"][1] / q["SELL"][0]
            if abs(sell - buy) / buy <= cfg["maker_max_spread"]:
                tight[client].add(symbol)
    return {c for c, s in tight.items() if len(s) >= cfg["maker_min_stocks"]}


def rank(clusters: list[dict]) -> list[dict]:
    """
    Score = mean percentile of the features across all clusters (a feature at 0 counts 0); best first. Clusters that are
    probably market makers keep EVERYDAY_WEIGHT of their score.
    """
    if not clusters:
        return []
    X = np.array([[c[f] for f in FEATURES] for c in clusters], dtype=float)
    P = np.column_stack([np.where(x > 0, _percentile(np.where(x > 0, x, np.nan)), 0.0) for x in X.T])
    z = (X - X.mean(axis=0)) / np.where(X.std(axis=0) > 0, X.std(axis=0), 1.0)
    for c, p, v, x in zip(clusters, P, z, X):
        c.update(score=round(float(p.mean()) * (EVERYDAY_WEIGHT if c.get("market_makers") else 1), 4), winner=FEATURES[int(np.argmax(np.where(x > 0, v, -np.inf)))])
    return sorted(clusters, key=lambda c: (-c["score"], c["members"]))


def proximity(edges: list, seeds: dict, as_of: date, everyday=frozenset(), cfg: dict | None = None) -> dict:
    """
    {stock: 0–1}: random walk with restart from the seed entities {entity: weight} over the disclosure links, as a share
    of the closest stock's value.
    """
    hubs = _hubs(edges, as_of, everyday, {**DEFAULTS, **(cfg or {})})
    links = [(e, h, x["w"]) for h in sorted(hubs) for e, x in sorted(hubs[h].items())]
    ents, names = sorted({l[0] for l in links}), sorted(hubs)
    start = np.array([seeds.get(e, 0.0) for e in ents])
    if not links or start.sum() <= 0:
        return {}
    ei, hi = {e: i for i, e in enumerate(ents)}, {h: i for i, h in enumerate(names)}
    e, h, w = np.array([ei[l[0]] for l in links]), np.array([hi[l[1]] for l in links]), np.array([l[2] for l in links])
    out_e, out_h = np.bincount(e, w, len(ents)), np.bincount(h, w, len(names))
    start = start / start.sum()
    x = start
    for _ in range(40):
        at_hub = np.bincount(h, x[e] * w / out_e[e], len(names))
        x = 0.15 * start + 0.85 * np.bincount(e, at_hub[h] * w / out_h[h], len(ents))
    stock = {n[2:]: at_hub[i] for n, i in hi.items() if n.startswith("S:")}
    top = max(stock.values(), default=0.0)
    return {s: round(float(v / top), 4) for s, v in stock.items() if v > 0} if top > 0 else {}


def planted_ring(as_of: date) -> list[dict]:
    """Synthetic edges: 6 entities rotating through 4 stocks, buying from each other (used by tests and the benchmark)."""
    from datetime import timedelta
    return [{"entity": -1 - i, "hub": f"S:~RING{s}", "type": "traded_in", "side": "BUY" if (i + turn) % 2 else "SELL",
             "day": as_of - timedelta(days=20 * s + 3 * turn)}
            for s in range(4) for i in range(6) for turn in (0, 1)]
