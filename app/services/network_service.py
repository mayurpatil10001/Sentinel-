"""
Public entity network: who is linked to which stocks, from exchange and SEBI disclosures only.

  names     every disclosed name is a mention; mentions are matched into entities by an append-only event log
  links     entity → stock or SEBI order, dated, with the source document (GraphStore port)
  clusters  recomputed only around the day's new links; rebuild() replays every day and gives the same result
  output    dataset network_proximity: how close each stock is to SEBI-named entities and to the top clusters
"""
from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Optional

import pandas as pd
from sqlalchemy.orm import Session

from app.db.models import EntityMention, EntityResolutionEvent, Instrument, NetworkCluster, NetworkDay
from app.detection import threshold_registry as reg
from app.detection.bulk_deal_roundtrip import everyday_traders, normalise_client
from app.nirikshak_ai.network import DISCLAIMER, clusters as cl
from app.nirikshak_ai.network.names import AUTO_MERGE, REVIEW, blocks, name_score, normalise, relation, replay, similarity

logger = logging.getLogger(__name__)
NAME_COLUMNS = {"bulk_deals": "client_name", "block_deals": "client_name", "sast": "acquirer_name", "shareholders": "holder_name"}
SOURCE_LABEL = {"bulk_deals": "NSE bulk deals", "block_deals": "NSE block deals", "sast": "SAST disclosure",
                "shareholders": "Shareholding pattern"}
# Funds, banks and insurers hold hundreds of stocks; their holdings say nothing about a connected group.
INSTITUTIONS = re.compile(r"MutualFund|^Banks|Insurance|^Institutions|Government|AlternativeInvestment|Provident|Sovereign|"
                          r"FinancialInstitutions|InstitutionsDomestic|InstitutionsForeign")
CATCH_UP_DAYS = 10
MAX_NEIGHBOURS = 60


# ── names → entities ─────────────────────────────────────────────────────────
def _log(db: Session, kind: str, payload: dict, actor: str = "engine") -> int:
    ev = EntityResolutionEvent(kind=kind, payload=payload, actor=actor)
    db.add(ev)
    db.flush()
    return ev.id


def add_names(db: Session, names: list[tuple[str, str, date]]) -> dict[str, int]:
    """[(name, source, day)] → {name: mention id}. New names join the best match, wait for review, or start an entity."""
    wanted = sorted({n.strip() for n, _s, _d in names if n and n.strip()})
    ids = {}
    for i in range(0, len(wanted), 500):
        ids.update({m.raw_name: m.id for m in db.query(EntityMention.raw_name, EntityMention.id)
                    .filter(EntityMention.raw_name.in_(wanted[i:i + 500]))})
    for raw, source, day in sorted({(n.strip(), s, d) for n, s, d in names if n and n.strip() and n.strip() not in ids}):
        base, form = normalise(raw)
        if raw in ids or not base:
            continue
        keys = blocks(base)
        best, match, related = 0.0, None, None
        for m in db.query(EntityMention).filter(EntityMention.block.in_(keys)).order_by(EntityMention.id):
            s = similarity((base, form), (m.base_name, m.legal_form))
            if s > best:
                best, match = s, m.entity_id
            if related is None and m.legal_form != form and name_score(base, m.base_name) >= AUTO_MERGE:
                related = (m.entity_id, relation(form, m.legal_form))
        row = EntityMention(raw_name=raw, base_name=base, legal_form=form, block=keys[1], entity_id=0, source=source, first_seen=day)
        db.add(row)
        db.flush()
        ids[raw] = row.id
        if best >= AUTO_MERGE:
            row.entity_id = match
            _log(db, "auto_merge", {"mention": row.id, "into": match, "score": round(best, 4)})
        else:
            row.entity_id = row.id
            _log(db, "new_entity", {"mention": row.id})
            if related:
                _log(db, "related", {"a": related[0], "b": row.id, "type": related[1]})
            if best >= REVIEW and not (related and related[0] == match):
                _log(db, "review", {"a": match, "b": row.id, "score": round(best, 4)})
    db.commit()
    return ids


def _events(db: Session) -> list:
    return [(e.id, e.kind, e.payload) for e in db.query(EntityResolutionEvent).order_by(EntityResolutionEvent.id)]


def replay_entities(db: Session) -> None:
    """Set every mention's entity from the event log."""
    of = replay(_events(db))
    db.bulk_update_mappings(EntityMention, [{"id": m, "entity_id": e} for m, e in of.items()])
    db.commit()


def entity_names(db: Session, ids) -> dict[int, dict]:
    """{entity id: {"name", "everyday"}}; the name is the entity's first disclosed one."""
    ids, out = sorted(set(ids)), {}
    for i in range(0, len(ids), 500):
        out.update({m.id: {"name": m.raw_name, "everyday": m.everyday}
                    for m in db.query(EntityMention).filter(EntityMention.id.in_(ids[i:i + 500]))})
    return out


def reviews(db: Session) -> list[dict]:
    """Pairs of similar names waiting for a person to decide."""
    evs = _events(db)
    of, done = replay(evs), {(p["a"], p["b"]) for _i, k, p in evs if k == "keep_separate"}
    pairs = [(of[p["a"]], of[p["b"]], p["score"]) for _i, k, p in evs if k == "review" and (p["a"], p["b"]) not in done]
    names = entity_names(db, [x for a, b, _s in pairs for x in (a, b)])
    return [{"a": a, "b": b, "name_a": names[a]["name"], "name_b": names[b]["name"], "similarity": s} for a, b, s in pairs if a != b]


def decide(db: Session, a: int, b: int, same: bool, actor: str) -> None:
    if not same:
        _log(db, "keep_separate", {"a": a, "b": b}, actor)
    else:
        moved = [i for (i,) in db.query(EntityMention.id).filter(EntityMention.entity_id == b).order_by(EntityMention.id)]
        _log(db, "merge", {"into": a, "other": b, "mentions": moved}, actor)
        db.query(EntityMention).filter(EntityMention.entity_id == b).update({"entity_id": a})
    db.commit()


def merges(db: Session) -> list[dict]:
    """Merges that can be undone, newest first."""
    undone = {p["event"] for _i, k, p in _events(db) if k == "unmerge"}
    rows = [e for e in db.query(EntityResolutionEvent).filter(EntityResolutionEvent.kind.in_(("merge", "auto_merge")))
            .order_by(EntityResolutionEvent.id.desc()) if e.id not in undone]
    names = entity_names(db, [x for e in rows for x in (e.payload["into"], e.payload.get("other", e.payload.get("mention")))])
    return [{"event": e.id, "kept": names[e.payload["into"]]["name"], "merged": names[e.payload.get("other", e.payload.get("mention"))]["name"],
             "by": "automatic" if e.kind == "auto_merge" else e.actor, "when": e.created_at.isoformat()[:16]} for e in rows]


def undo_merge(db: Session, event_id: int, actor: str) -> None:
    if not any(m["event"] == event_id for m in merges(db)):
        raise ValueError("That merge was already undone.")
    _log(db, "unmerge", {"event": event_id}, actor)
    replay_entities(db)


def separate_legal_forms(db: Session, actor: str) -> list[dict]:
    """
    Undo automatic merges of names with different legal forms (a person and their HUF, say), logged as unmerge and
    related events by `actor`. Brackets used to hide the form, so mentions are normalised again first. Safe to repeat.
    """
    by_id = {m.id: m for m in db.query(EntityMention)}
    for m in by_id.values():
        m.base_name, m.legal_form = normalise(m.raw_name)
    done = {p["event"] for _i, k, p in _events(db) if k == "unmerge"}
    out = []
    for e in db.query(EntityResolutionEvent).filter(EntityResolutionEvent.kind == "auto_merge").order_by(EntityResolutionEvent.id).all():
        a, b = by_id[e.payload["into"]], by_id[e.payload["mention"]]
        if e.id not in done and a.legal_form != b.legal_form:
            _log(db, "unmerge", {"event": e.id}, actor)
            _log(db, "related", {"a": a.id, "b": b.id, "type": relation(a.legal_form, b.legal_form)}, actor)
            out.append({"kept": a.raw_name, "separated": b.raw_name, "type": relation(a.legal_form, b.legal_form)})
    db.commit()
    replay_entities(db)
    return out


def related_links(db: Session, entities) -> list[dict]:
    """Links between same-named entities of different legal forms ("huf_of", ...), for the map."""
    evs = _events(db)
    of, wanted = replay(evs), set(entities)
    when = dict(db.query(EntityResolutionEvent.id, EntityResolutionEvent.created_at).filter(EntityResolutionEvent.kind == "related"))
    out = []
    for i, k, p in evs:
        a, b = (of.get(p["a"]), of.get(p["b"])) if k == "related" else (None, None)
        if a is not None and a != b and (a in wanted or b in wanted):
            names = entity_names(db, [a, b])
            out.append({"a": f"E:{b}", "b": f"E:{a}", "type": p["type"], "day": when[i].date().isoformat(), "side": "",
                        "doc": f"Same name, different legal form: {names[b]['name']} / {names[a]['name']}"})
    return out


# ── disclosures → links ──────────────────────────────────────────────────────
def _rows(platform, name: str, day: date) -> list[dict]:
    rows = platform.market_store.read(name, day, day).to_dict("records")
    if name == "shareholders":
        rows = [r for r in rows if r["holder_name"] and (r["promoter"] or not INSTITUTIONS.search(r["category"]))]
    return rows


def _link(mention: int, name: str, r: dict, day: date) -> dict:
    kind, side = "traded_in", ""
    if name == "shareholders":
        kind = "promoter_of" if r["promoter"] else "co_holder"
    elif name == "sast":
        kind = "promoter_of" if r["promoter"] else "traded_in"
        side = {"Acquisition": "BUY", "Sale": "SELL"}.get(r["side"], "")
    else:
        side = str(r["side"]).upper()
    doc = f"{SOURCE_LABEL[name]}, {day:%d %b %Y} {r.get('source_url') or ''}".strip()
    return {"src": f"M:{mention}", "hub": f"S:{r['symbol']}", "type": kind, "day": day, "side": side, "doc": doc}


def add_order(platform, db: Session, ref: str, day: date, noticees: list[str], symbols: list[str], url: str) -> int:
    """A SEBI order a person has confirmed: its noticees are linked to the order and to the stocks it is about."""
    ids = add_names(db, [(n, "sebi_orders", day) for n in noticees])
    return platform.graph_store.add_links(
        {"src": f"M:{m}", "hub": hub, "type": cl.ORDER, "day": day, "side": "", "doc": f"SEBI order {ref} {url}".strip()}
        for m in sorted(set(ids.values())) for hub in [f"O:{ref}", *(f"S:{s}" for s in symbols)])


def _sync_day(platform, db: Session, day: date) -> list[dict]:
    rows = [(ds, r) for ds in NAME_COLUMNS for r in _rows(platform, ds, day)]
    ids = add_names(db, [(r[NAME_COLUMNS[ds]], ds, day) for ds, r in rows])
    links = [_link(ids[r[NAME_COLUMNS[ds]].strip()], ds, r, day) for ds, r in rows if r[NAME_COLUMNS[ds]].strip() in ids]
    db.merge(NetworkDay(day=day, links=platform.graph_store.add_links(links)))
    db.commit()
    return links


# ── clusters ─────────────────────────────────────────────────────────────────
class _Graph:
    """Links around some nodes, with mentions resolved to entities."""

    def __init__(self, platform, db: Session, as_of: date, cfg: dict):
        self.gs, self.as_of, self.start = platform.graph_store, as_of, as_of - timedelta(days=cfg["window_days"])
        self.of, self.mentions, self.everyday = {}, defaultdict(list), set()
        for m, e, everyday in db.query(EntityMention.id, EntityMention.entity_id, EntityMention.everyday):
            self.of[m] = e
            self.mentions[e].append(m)
            if everyday:
                self.everyday.add(e)

    def edges(self, hubs=(), entities=()) -> list[dict]:
        nodes = [*hubs, *(f"M:{m}" for e in entities for m in self.mentions[e])]
        return [{"entity": self.of[int(x["src"][2:])], **x} for x in self.gs.links(nodes, None, self.as_of)
                if x["day"] >= self.start or x["type"] == cl.ORDER]


def _config() -> dict:
    from app.services.verdict_service import config
    return {**cl.DEFAULTS, **(config().get("network") or {})}


def graph(platform, db: Session, as_of: date) -> _Graph:
    return _Graph(platform, db, as_of, _config())


def _illiquid(ms, day: date) -> set:
    days = [d for d in ms.dates("cm_bhavcopy") if d <= day][-20:]
    if not days:
        return set()
    t = ms.read("cm_bhavcopy", days[0], days[-1], columns=["symbol", "turnover"]).groupby("symbol")["turnover"].median() / 1e7
    return set(t[t < reg.get("pump_illiquid_turnover_cr")].index)


def _update_clusters(platform, db: Session, day: date, links: list[dict], cfg: dict) -> None:
    """Recompute only the clusters near the new links; the others keep their members and features."""
    g = _Graph(platform, db, day, cfg)
    near = {e["entity"] for e in g.edges(hubs={x["hub"] for x in links})} | {g.of[int(x["src"][2:])] for x in links}
    old = db.query(NetworkCluster).all()
    hit = [c for c in old if near & set(c.data["members"]) or c.last_day < g.start]
    region = near | {e for c in hit for e in c.data["members"]}
    found = cl.find(g.edges(entities=region), day, _illiquid(platform.market_store, day), g.everyday, cfg) if region else []
    _mark_market_makers(platform, db, day, found, cfg)
    keep = [c.data for c in old if c not in hit]
    for c in old:
        db.delete(c)
    for c in cl.rank(keep + [{**c, "last_day": c["last_day"].isoformat()} for c in found]):
        db.add(NetworkCluster(data=c, score=c["score"], last_day=date.fromisoformat(c["last_day"])))
    db.commit()


def _mark_market_makers(platform, db: Session, day: date, found: list[dict], cfg: dict) -> None:
    """While the everyday-trader list has fewer days than it needs, flag clusters at least half made of market makers."""
    from app.services.public_detection_service import _deals
    ms = platform.market_store
    if not found or not any(d <= day for d in ms.dates("cm_bhavcopy"))             or len([d for d in ms.dates("bulk_deals") if d <= day]) >= reg.get("bulk_everyday_days"):
        return
    makers = cl.market_makers(_deals(ms, day, {}), normalise_client, cfg)
    names = entity_names(db, [e for c in found for e in c["members"]])
    for c in found:
        c["market_makers"] = sum(normalise_client(names[e]["name"]) in makers for e in c["members"]) * 2 >= len(c["members"])


def _proximity(platform, db: Session, day: date, cfg: dict) -> dict:
    g = _Graph(platform, db, day, cfg)
    ranked = db.query(NetworkCluster).order_by(NetworkCluster.score.desc(), NetworkCluster.id).all()
    seeds = {g.of[m]: 1.0 for (m,) in db.query(EntityMention.id).filter(EntityMention.source == "sebi_orders")}
    for c in ranked[:max(1, int(len(ranked) * cfg["top_share"]))]:
        seeds.update({e: max(seeds.get(e, 0.0), c.score) for e in c.data["members"] if e not in g.everyday})
    first = g.edges(entities=seeds)
    second = g.edges(hubs={e["hub"] for e in first})
    return cl.proximity(second + [e for e in first if e["hub"].startswith("S:") and e not in second], seeds, day, g.everyday, cfg)


def _flag_everyday(platform, db: Session, day: date) -> None:
    from app.services.public_detection_service import _deals
    if not [d for d in platform.market_store.dates("cm_bhavcopy") if d <= day]:
        return
    names = everyday_traders(_deals(platform.market_store, day, {}))
    for m in db.query(EntityMention).filter(EntityMention.source.in_(("bulk_deals", "block_deals"))):
        m.everyday = normalise_client(m.raw_name) in names
    db.commit()


def _disclosure_days(platform, db: Session, until: date) -> list[date]:
    done = {d for (d,) in db.query(NetworkDay.day)}
    return sorted({d for ds in NAME_COLUMNS for d in platform.market_store.dates(ds) if d <= until} - done)


def run_day(platform, db: Session, day: date, catch_up: int = CATCH_UP_DAYS) -> dict:
    """
    Daily step: add new disclosures, update the clusters they touch, write each stock's proximity. Days are only added in
    order; older ones wait for rebuild(), so no past day's proximity is ever computed from later disclosures.
    """
    cfg, waiting = _config(), _disclosure_days(platform, db, day)
    last = max((d for (d,) in db.query(NetworkDay.day)), default=date.min)
    todo, links = [d for d in waiting if d > last][-catch_up:], 0      # [-0:] is every day
    if day < last:                                                     # the graph already knows later days
        rows = platform.market_store.read("network_proximity", day, day)
        return {"proximity": dict(zip(rows.get("symbol", []), rows.get("proximity", []))), "new_links": 0,
                "days_waiting": len(waiting), "clusters": db.query(NetworkCluster).count(), "top_clusters": [], "planted_ring_rank": None}
    for d in todo or [day]:
        new = _sync_day(platform, db, d) if todo else []
        links += len(new)
        _flag_everyday(platform, db, d)
        _update_clusters(platform, db, d, new, cfg)
        prox = _proximity(platform, db, d, cfg)
        platform.market_store.write("network_proximity", d, pd.DataFrame({"symbol": list(prox), "proximity": list(prox.values())},
                                                                         columns=["symbol", "proximity"]).astype({"proximity": float}))
    return {"proximity": prox, "new_links": links, "days_waiting": len(waiting) - len(todo), "clusters": db.query(NetworkCluster).count(),
            "top_clusters": top_clusters(db, 5), "planted_ring_rank": _planted_ring_rank(db, day)}


def _planted_ring_rank(db: Session, day: date) -> int:
    """Benchmark (reported only): where a synthetic ring of 6 would rank among today's clusters."""
    ring = cl.find(cl.planted_ring(day), day, {f"~RING{i}" for i in range(4)})[0]
    ranked = cl.rank([c.data for c in db.query(NetworkCluster)] + [{**ring, "last_day": day.isoformat()}])
    return 1 + next(i for i, c in enumerate(ranked) if c["members"] == ring["members"])


def refuse_in_market_hours(what: str, now: Optional[datetime] = None) -> datetime:
    """Heavy manual work waits until the live scan is over. Returns the time in India."""
    now = now or datetime.utcnow() + timedelta(hours=5, minutes=30)
    if now.weekday() < 5 and (9, 0) <= (now.hour, now.minute) < (15, 45):
        raise RuntimeError(f"{what} during market hours (09:00–15:45 IST). Try again later.")
    return now


def rebuild(platform, db: Session, now: Optional[datetime] = None) -> dict:
    """Manual: rebuild links and clusters from every stored disclosure. Not during market hours."""
    now = refuse_in_market_hours("The network can't be rebuilt", now)
    orders = [x for x in platform.graph_store.links([f"M:{m}" for (m,) in db.query(EntityMention.id)]) if x["type"] == cl.ORDER]
    platform.graph_store.clear_links()
    platform.graph_store.add_links(orders)                # confirmed orders are people's decisions, not stored disclosures
    db.query(NetworkCluster).delete()
    db.query(NetworkDay).delete()
    db.commit()
    separate_legal_forms(db, "system")
    return run_day(platform, db, now.date(), catch_up=0)


# ── what the desktop shows ───────────────────────────────────────────────────
def top_clusters(db: Session, n: int = 200) -> list[dict]:
    rows = db.query(NetworkCluster).order_by(NetworkCluster.score.desc(), NetworkCluster.id).limit(n).all()
    names = entity_names(db, [e for c in rows for e in c.data["members"]])
    return [{"rank": i, "score": c.score, "reason": cl.MARKET_MAKERS if c.data.get("market_makers") else cl.LABELS[c.data["winner"]], "members": len(c.data["members"]),
             "stocks": len(c.data["stock_names"]), "stock_names": c.data["stock_names"], "entities": c.data["members"],
             "everyday": sum(names[e]["everyday"] for e in c.data["members"]),
             "names": [names[e]["name"] for e in c.data["members"]], "last_day": c.data["last_day"]} for i, c in enumerate(rows, 1)]


def find_node(db: Session, text: str) -> str:
    """A stock by symbol, else the first entity with that text in a disclosed name."""
    if db.query(Instrument.id).filter(Instrument.symbol == text.upper()).first():
        return f"S:{text.upper()}"
    hit = db.query(EntityMention.entity_id).filter(EntityMention.raw_name.icontains(text, autoescape=True)).order_by(EntityMention.id).first()
    return f"E:{hit[0]}" if hit else f"S:{text.upper()}"


def _links(platform, db: Session, nodes: list, start, end) -> list[dict]:
    """Links of these graph nodes as entity → hub, newest first, with same-day opposite trades between entities."""
    found = platform.graph_store.links(nodes, start, end)
    ids, of = sorted({int(x["src"][2:]) for x in found}), {}
    for i in range(0, len(ids), 500):
        of.update({m: e for m, e in db.query(EntityMention.id, EntityMention.entity_id).filter(EntityMention.id.in_(ids[i:i + 500]))})
    out = [{"a": f"E:{of[int(x['src'][2:])]}", "b": x["hub"], "type": x["type"], "day": x["day"].isoformat(), "side": x["side"],
            "doc": x["doc"]} for x in found]
    sides = defaultdict(lambda: {"BUY": set(), "SELL": set(), "BOTH": set()})
    for x in out:
        if x["type"] == "traded_in" and x["side"]:
            sides[(x["b"], x["day"], x["doc"])][x["side"]].add(x["a"])
    for (hub, day, doc), s in sorted(sides.items()):
        for a in sorted(s["BUY"]):
            out += [{"a": a, "b": b, "type": "counterparty_same_day", "day": day, "side": "", "doc": f"{doc}, {hub[2:]}"}
                    for b in sorted(s["SELL"] - {a})]
    return sorted(out, key=lambda x: x["day"], reverse=True)


def _map(db: Session, links: list[dict], keep: set, types, hidden: int = 0) -> dict:
    links = [x for x in links if x["a"] in keep and x["b"] in keep and (not types or x["type"] in types)]
    used = sorted({n for x in links for n in (x["a"], x["b"])})
    names = entity_names(db, [int(n[2:]) for n in used if n.startswith("E:")])
    return {"links": links, "hidden": hidden, "disclaimer": DISCLAIMER, "nodes": {
        n: {"label": names[int(n[2:])]["name"], "everyday": names[int(n[2:])]["everyday"]} if n.startswith("E:")
        else {"label": n[2:], "everyday": False} for n in used}}


def neighbourhood(platform, db: Session, node: str, types=None, start: Optional[date] = None, end: Optional[date] = None) -> dict:
    """One step from a stock ("S:X"), an order ("O:ref") or an entity ("E:id"): nodes and links with their documents."""
    nodes = [f"M:{m}" for (m,) in db.query(EntityMention.id).filter(EntityMention.entity_id == int(node[2:]))] if node.startswith("E:") else [node]
    links = _links(platform, db, nodes, start, end) + (related_links(db, [int(node[2:])]) if node.startswith("E:") else [])
    others = list(dict.fromkeys(n for x in links if not types or x["type"] in types for n in (x["a"], x["b"]) if n != node))
    return _map(db, links, {node, *others[:MAX_NEIGHBOURS]}, types, max(0, len(others) - MAX_NEIGHBOURS))


def cluster_map(platform, db: Session, entities: list, stocks: list, types=None, start: Optional[date] = None, end: Optional[date] = None) -> dict:
    """The links between one cluster's entities and the stocks they share."""
    links = _links(platform, db, [f"S:{s}" for s in stocks], start, end) + related_links(db, entities)
    return _map(db, links, {f"E:{e}" for e in entities} | {f"S:{s}" for s in stocks}, types)


def stats(db: Session) -> dict:
    kinds = Counter(k for (k,) in db.query(EntityResolutionEvent.kind))
    return {"names": db.query(EntityMention).count(), "entities": db.query(EntityMention.entity_id).distinct().count(),
            "everyday": db.query(EntityMention.entity_id).filter(EntityMention.everyday).distinct().count(),
            "clusters": db.query(NetworkCluster).count(), "days": db.query(NetworkDay).count(), "events": dict(kinds)}
