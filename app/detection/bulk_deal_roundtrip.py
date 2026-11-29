"""
Bulk/block-deal round trip (architecture L2 #2): the same client buys and
sells the same scrip within N days in disclosed bulk or block deals.

Input: deal rows (dicts: day, symbol, client_name, side BUY/SELL, quantity,
price), e.g. MarketStore bulk_deals + block_deals. Client names are
compared after normalising case, punctuation and spacing only.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

from app.detection import near_miss
from app.detection import threshold_registry as reg
from app.detection.public_common import PUBLIC_DATA_NOTE, PublicSignal, clamp01, severity

NAME = "bulk_deal_roundtrip"


def normalise_client(name: str) -> str:
    """'Alpha Trading L.L.P.' and 'ALPHA TRADING LLP' → 'ALPHA TRADING LLP'."""
    s = str(name).upper().replace(".", "")
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def detect_bulk_deal_roundtrips(deals: list[dict], as_of: date) -> list[PublicSignal]:
    """Round trips whose later leg is on or before `as_of` and within the window. One signal per client+scrip."""
    window = reg.get("bulk_roundtrip_days")
    legs = defaultdict(lambda: {"BUY": [], "SELL": []})
    for d in deals:
        side = str(d["side"]).upper()
        if side in ("BUY", "SELL") and d["day"] <= as_of and d.get("quantity"):
            legs[(normalise_client(d["client_name"]), d["symbol"])][side].append(d)
    out = []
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
                    continue
                cand = (match, -gap, b, s)
                best = cand if best is None or cand[:2] > best[:2] else best
        if best is None:
            if near is not None:
                near_miss.record(NAME, "bulk_roundtrip_min_match", near, min_match, as_of,
                                 {"client": client, "match": round(near, 4)}, symbol=symbol, segment=seg)
            continue
        match, neg_gap, b, s = best
        gap = -neg_gap
        score = clamp01(0.35 + 0.4 * match + 0.05 * (window - gap))
        first, second = (b, s) if b["day"] <= s["day"] else (s, b)
        expl = (f"{symbol}: {b['client_name']} bought {int(b['quantity']):,} at ₹{float(b['price']):,.2f} and sold "
                f"{int(s['quantity']):,} at ₹{float(s['price']):,.2f} within {gap} day(s) "
                f"({first['day']} {first['side'].lower()}, {second['day']} {second['side'].lower()}); "
                f"the smaller leg is {match:.0%} of the larger. A disclosed round trip can create volume without a "
                f"change of ownership. {PUBLIC_DATA_NOTE}")
        out.append(PublicSignal(NAME, symbol, as_of, score, severity(score), expl,
                                {"client": b["client_name"], "buy_day": b["day"].isoformat(),
                                 "sell_day": s["day"].isoformat(), "buy_qty": b["quantity"],
                                 "sell_qty": s["quantity"], "match": match, "gap_days": gap}))
    return out
