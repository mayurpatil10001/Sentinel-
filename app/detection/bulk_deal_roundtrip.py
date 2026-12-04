"""
Bulk/block-deal round trip (architecture L2 #2): the same client buys and sells the same scrip within N days
in disclosed bulk or block deals.

Input: deal rows (dicts: day, symbol, client_name, side BUY/SELL, quantity, price), e.g. MarketStore bulk_deals +
block_deals. Client names are compared after normalising case, punctuation and spacing only.

Everyday traders (high-frequency and proprietary firms that trade in and out of many stocks) are learned from the
deals themselves, never from a list of names, and don't count. One signal per stock lists every remaining client.
A high score needs extra evidence: an illiquid stock, a large price move, ASM/GSM membership, or one client whose own
round trip is a large part of the day's volume.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from typing import Optional

from app.detection import near_miss
from app.detection import threshold_registry as reg
from app.detection.public_common import PUBLIC_DATA_NOTE, PublicSignal, clamp01, severity

NAME = "bulk_deal_roundtrip"


def normalise_client(name: str) -> str:
    """'Alpha Trading L.L.P.' and 'ALPHA TRADING LLP' → 'ALPHA TRADING LLP'."""
    s = str(name).upper().replace(".", "")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def everyday_traders(deals: list[dict]) -> set[str]:
    """
    Clients that traded at least `bulk_everyday_min_symbols` different stocks and round-tripped on the same day in
    at least `bulk_everyday_min_share` of their deals (a deal = one client in one stock on one day).
    """
    legs = defaultdict(lambda: {"BUY": 0.0, "SELL": 0.0})
    for d in deals:
        side = str(d["side"]).upper()
        if side in ("BUY", "SELL") and d.get("quantity"):
            legs[(normalise_client(d["client_name"]), d["symbol"], d["day"])][side] += float(d["quantity"])
    symbols, trips, total = defaultdict(set), defaultdict(int), defaultdict(int)
    for (client, symbol, _day), q in legs.items():
        symbols[client].add(symbol)
        total[client] += 1
        trips[client] += min(q.values()) / max(q.values()) >= reg.get("bulk_roundtrip_min_match")
    return {c for c in total if len(symbols[c]) >= reg.get("bulk_everyday_min_symbols")
            and trips[c] / total[c] >= reg.get("bulk_everyday_min_share")}


def _best_trips(deals: list[dict], as_of: date, everyday) -> dict:
    """{symbol: [(match, gap, client, buy, sell), ...]} for round trips completing on `as_of`, best match first."""
    window = reg.get("bulk_roundtrip_days")
    legs = defaultdict(lambda: {"BUY": [], "SELL": []})
    for d in deals:
        side, client = str(d["side"]).upper(), normalise_client(d["client_name"])
        if side in ("BUY", "SELL") and d["day"] <= as_of and d.get("quantity") and client not in everyday:
            legs[(client, d["symbol"])][side].append(d)
    out = defaultdict(list)
    for (client, symbol), sides in sorted(legs.items()):
        best, near = None, None
        seg = next((d.get("segment") for d in sides["BUY"] + sides["SELL"] if d.get("segment")), None)
        min_match = reg.get("bulk_roundtrip_min_match", seg)
        for b in sides["BUY"]:
            for s in sides["SELL"]:
                gap = abs((s["day"] - b["day"]).days)
                if gap > window or max(b["day"], s["day"]) != as_of:
                    continue          # report a round trip once, on the day it completes
                small, large = sorted((float(b["quantity"]), float(s["quantity"])))
                match = small / large
                if match < min_match:
                    near = match if near is None else max(near, match)
                elif best is None or (match, -gap) > (best[0], -best[1]):
                    best = (match, gap, client, b, s)
        if best is not None:
            out[symbol].append(best)
        elif near is not None:
            near_miss.record(NAME, "bulk_roundtrip_min_match", near, min_match, as_of,
                             {"client": client, "match": round(near, 4)}, symbol=symbol, segment=seg)
    return {s: sorted(t, key=lambda x: (-x[0], x[1], x[2])) for s, t in out.items()}


def _extra_evidence(ctx: dict) -> list[str]:
    out = []
    t, r = ctx.get("median_turnover_cr"), ctx.get("ret_pct")
    if t is not None and t < reg.get("pump_illiquid_turnover_cr"):
        out.append(f"illiquid stock (median turnover ₹{t:.2f} cr/day)")
    if r is not None and abs(r) >= reg.get("bulk_large_move_pct"):
        out.append(f"price moved {r:+.1f}% that day")
    if ctx.get("surveillance"):
        out.append(f"on the {ctx['surveillance']} surveillance list")
    return out


def _concentration(clients: list[dict]) -> Optional[dict]:
    """The client with the largest real round trip (both legs within 15 %), if it is ≥ 10 % of the day's volume."""
    real = [c for c in clients if c["match"] >= reg.get("bulk_concentration_min_match")
            and (c["share_of_volume"] or 0) >= reg.get("bulk_concentration_min_share")]
    return max(real, key=lambda c: c["share_of_volume"], default=None)


def _concentration_cap(share: float) -> float:
    """Highest score on concentration alone: grows from the weak to the strong share."""
    lo, hi = reg.get("bulk_concentration_min_share"), reg.get("bulk_concentration_strong_share")
    weak, strong = reg.get("bulk_score_concentration_weak"), reg.get("bulk_score_concentration_strong")
    return weak + (strong - weak) * clamp01((share - lo) / (hi - lo))


def detect_bulk_deal_roundtrips(deals: list[dict], as_of: date, everyday=frozenset(), context: Optional[dict] = None,
                                trader_days: Optional[int] = None) -> list[PublicSignal]:
    """
    One signal per stock whose round trips complete on `as_of`. everyday: normalised client names to ignore.
    context: {symbol: {"volume", "ret_pct", "median_turnover_cr", "surveillance"}} (missing values = unknown).
    trader_days: days of deals the everyday-trader list was learned from; too few is said in every explanation.
    """
    window, out, need = reg.get("bulk_roundtrip_days"), [], int(reg.get("bulk_everyday_days"))
    note = "" if trader_days is None or trader_days >= need else f" Trader list incomplete ({trader_days}/{need} days)."
    for symbol, trips in sorted(_best_trips(deals, as_of, everyday).items()):
        ctx = (context or {}).get(symbol, {})
        match, gap, _c, b0, s0 = trips[0]
        extra = _extra_evidence(ctx)
        score = clamp01(0.35 + 0.4 * match + 0.05 * (window - gap))
        clients, parts = [], []
        for m, g, _client, b, s in trips:
            share = min(float(b["quantity"]), float(s["quantity"])) / ctx["volume"] if ctx.get("volume") else None
            clients.append({"client": b["client_name"], "match": round(m, 4), "gap_days": g,
                            "share_of_volume": None if share is None else round(share, 4)})
            parts.append(f"{b['client_name']} "
                         + ("" if share is None else f"({share:.1%} of the day's volume) ")
                         + f"bought {int(b['quantity']):,} at ₹{float(b['price']):,.2f} on {b['day']} and sold "
                         f"{int(s['quantity']):,} at ₹{float(s['price']):,.2f} on {s['day']} ({m:.0%} matched)")
        top = _concentration(clients)
        if not extra:
            score = min(score, _concentration_cap(top["share_of_volume"]) if top else
                        reg.get("bulk_score_without_evidence"))
        if top:
            strong = top["share_of_volume"] >= reg.get("bulk_concentration_strong_share")
            extra.append(f"one client's round trip was {top['share_of_volume']:.0%} of the day's volume"
                         + (" (strong)" if strong else ""))
        expl = (f"{symbol}: {len(trips)} client(s) both bought and sold in disclosed bulk/block deals: "
                f"{'; '.join(parts)}. A disclosed round trip can create volume without a change of ownership. "
                f"Extra evidence: {', '.join(extra) or 'none, so the score is capped'}.{note} {PUBLIC_DATA_NOTE}")
        out.append(PublicSignal(NAME, symbol, as_of, score, severity(score), expl,
                                {"clients": clients, "clients_count": len(trips), "extra_evidence": extra,
                                 "client": b0["client_name"], "buy_day": b0["day"].isoformat(),
                                 "sell_day": s0["day"].isoformat(), "match": match, "gap_days": gap}))
    return out
