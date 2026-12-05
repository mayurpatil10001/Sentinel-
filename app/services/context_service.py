"""
Context checks for one alert (Review Queue): ordinary explanations to rule out before giving a verdict.

Each check returns "ok" (points to an ordinary explanation, or nothing unusual), "warn" (look closer), "unclear" (too
little data to call it ordinary) or "none" (no data, or it doesn't apply), with its source. The suggestion line is only a reading aid: it is never stored, never a
verdict, and the AI never sees it.

Most checks read the stored NSE files. Company announcements, corporate actions and the industry list are downloaded
through NSEFetcher (one request per 1.5 s) and kept in <data_dir>/raw/context. After a refusal NSE isn't asked again
for PAUSE_S.
"""
from __future__ import annotations

import io
import json
import logging
import re
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from app.nirikshak_ai.network import DISCLAIMER
from app.nirikshak_ai.network.clusters import ORDER

logger = logging.getLogger(__name__)
API = "https://www.nseindia.com/api/"
INDUSTRY_URL = "https://nsearchives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv"
PAUSE_S, REFRESH, MAX_RESULTS = 600, timedelta(hours=6), 500
MARKET_CLOSE = timedelta(hours=15, minutes=30)
CLOSE = 0.5                       # network closeness worth a look
PRICE_CHANGING = re.compile(r"bonus|split|sub-division|consolidation|rights|demerger|capital reduction", re.I)
LABELS = {"news": "Company news (±3 days)", "actions": "Corporate actions (±5 days)", "market": "Move vs NIFTY and sector",
          "events": "Expiry, rebalance, F&O changes", "traders": "Bulk-deal clients", "delivery": "Delivery % vs usual",
          "surveillance": "ASM / GSM list", "network": "Links in public disclosures",
          "fingerprint": "Resembles a past case", "sebi": "Earlier SEBI orders"}
# which "ok" checks can explain which pattern
_MOVES = {"price_anomaly", "volume_spike", "sustained_volume", "momentum_reversal", "thin_volume_pump", "l3_anomaly",
          "volume_delivery_divergence"}
EXPLAINS = {"news": _MOVES | {"circuit_streak", "pump_lifecycle"}, "actions": _MOVES | {"circuit_streak", "basis_distortion"},
            "market": {"price_anomaly", "volume_spike", "sustained_volume", "l3_anomaly"},
            "events": {"volume_spike", "sustained_volume", "l3_anomaly"}, "traders": {"bulk_deal_roundtrip"}}

_lock = threading.Lock()
_fetcher = None
_paused_until = 0.0
_results: dict = {}


def _request(url: str, json_api: bool) -> bytes:
    global _fetcher
    from app.ingest.fetch import NSEFetcher
    _fetcher = _fetcher or NSEFetcher()
    raw = _fetcher.fetch(SimpleNamespace(name="context", json_api=json_api, url=lambda _day: url), date.today())
    if raw is None:
        raise ValueError("NSE has no such file")
    return raw


def _download(platform, name: str, url: str, final_after: date, json_api: bool = True) -> bytes:
    """From disk when saved after `final_after` (the window is complete) or less than REFRESH ago; else from NSE."""
    global _paused_until
    path = Path(platform.data_dir) / "raw" / "context" / name
    with _lock:
        if path.exists():
            saved = datetime.fromtimestamp(path.stat().st_mtime)
            if saved.date() > final_after or datetime.now() - saved < REFRESH:
                return path.read_bytes()
        if time.monotonic() < _paused_until:
            raise ConnectionError("NSE refused a request; waiting before asking again")
        try:
            raw = _request(url, json_api)
            if json_api:
                json.loads(raw)                      # an error page must never be cached
        except Exception:
            _paused_until = time.monotonic() + PAUSE_S
            raise
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".part")
        tmp.write_bytes(raw)
        tmp.replace(path)
        return raw


def _rows(raw: bytes) -> list:
    doc = json.loads(raw)
    return doc if isinstance(doc, list) else doc.get("data") or []


def _span(day: date, days: int) -> tuple:
    a, b = day - timedelta(days=days), day + timedelta(days=days)
    return b, f"from_date={a:%d-%m-%Y}&to_date={b:%d-%m-%Y}"


# ── the checks: (platform, symbol, day, is_index) → (status, text, source) ────────────────────────────────────
def _news(p, symbol, day, is_index):
    from app.detection.pre_announcement import is_price_sensitive
    src = "NSE corporate announcements"
    if is_index:
        return "none", "An index has no company news.", src
    end, span = _span(day, 3)
    s = quote(symbol, safe="")
    rows = _rows(_download(p, f"news_{s}_{day}.json", f"{API}corporate-announcements?index=equities&symbol={s}&{span}", end))
    big = sorted((datetime.strptime(r["an_dt"], "%d-%b-%Y %H:%M:%S"), r["desc"]) for r in rows if is_price_sensitive(r["desc"]))
    text = lambda items: "; ".join(f"{d} ({t:%d %b %H:%M})" for t, d in items[:3])
    close = datetime.combine(day, datetime.min.time()) + MARKET_CLOSE
    before, later = [x for x in big if x[0] <= close], [x for x in big if x[0] > close]
    if before:
        return "ok", f"Price-sensitive news before or during the event: {text(before)}.", src
    if later:
        return "warn", f"Price-sensitive news came only after the event: {text(later)}.", src
    return "none", f"No price-sensitive news ({len(rows)} other announcements)." if rows else "No announcements.", src


def _actions(p, symbol, day, is_index):
    src = "NSE corporate actions"
    if is_index:
        return "none", "Doesn't apply to an index.", src
    end, span = _span(day, 5)
    rows = _rows(_download(p, f"actions_{day}.json", f"{API}corporates-corporateActions?index=equities&{span}", end))
    mine = [(datetime.strptime(r["exDate"], "%d-%b-%Y").date(), r["subject"].strip()) for r in rows
            if r["symbol"] == symbol and r.get("exDate") not in (None, "", "-")]
    if not mine:
        return "none", "None.", src
    text = "; ".join(f"{s} (ex-date {d:%d %b})" for d, s in sorted(mine))
    changed = any(PRICE_CHANGING.search(s) and abs((d - day).days) <= 1 for d, s in mine)
    return ("ok", f"{text}. Stored prices are not adjusted for it.", src) if changed else ("none", f"{text}.", src)


def _returns(p, day) -> tuple:
    """({stock: % move}, {index: % move}) from the previous stored day to `day`."""
    ms, out = p.market_store, []
    for ds, col in (("cm_bhavcopy", "close"), ("fo_bhavcopy", "underlying")):
        days = [d for d in ms.dates(ds) if d <= day][-2:]
        if len(days) < 2 or days[-1] != day:
            out.append({})
            continue
        a, b = (ms.read(ds, d, d, columns=["symbol", col]).drop_duplicates("symbol").set_index("symbol")[col] for d in days)
        out.append(((b / a - 1) * 100).dropna().to_dict())
    return tuple(out)


def _industry_list(p):
    import pandas as pd
    # the industry list changes rarely: refreshed monthly
    return pd.read_csv(io.BytesIO(_download(p, f"industry_{date.today():%Y-%m}.csv", INDUSTRY_URL, date.min, False))).set_index("Symbol")["Industry"]


def industries(p) -> dict:
    """{stock: industry}; empty when NSE's list can't be read."""
    try:
        return _industry_list(p).to_dict()
    except Exception as e:
        logger.info("Industry list unavailable: %s", e)
        return {}


def saved_industries(p) -> dict:
    """{stock: industry} from the newest industry list already on disk; never downloads (the daily loop uses it)."""
    import pandas as pd
    files = sorted((Path(p.data_dir) / "raw" / "context").glob("industry_*.csv"))
    try:
        return pd.read_csv(files[-1]).set_index("Symbol")["Industry"].to_dict() if files else {}
    except Exception as e:
        logger.info("Saved industry list unreadable: %s", e)
        return {}


def _market(p, symbol, day, is_index):
    import pandas as pd
    from app.detection.fyers_adapters import FUTURES_ROOT
    src = "NSE CM and F&O bhavcopy, NSE industry list"
    root = FUTURES_ROOT.get(symbol, symbol)
    stocks, indices = _returns(p, day)
    own = (indices if is_index else stocks).get(root)
    nifty = indices.get("NIFTY")
    if own is None or nifty is None:
        return "none", "No stored prices to compare for this day.", src
    peers, parts = [nifty], [f"{symbol} {own:+.1f}%", f"NIFTY {nifty:+.1f}%"]
    if not is_index:
        try:
            ind = _industry_list(p)
            name = ind.get(symbol)
            moves = [stocks[s] for s in ind[ind == name].index if s in stocks and s != symbol]
            if moves:
                peers.append(float(pd.Series(moves).median()))
                parts.append(f"{name} {peers[-1]:+.1f}% (median of {len(moves)})")
            else:
                parts.append("not in NSE's industry list")
        except Exception as e:
            logger.info("Industry list unavailable: %s", e)
            parts.append("sector not available")
    text = ", ".join(parts) + "."
    best = max(peers, key=lambda m: m if own > 0 else -m)
    if root != "NIFTY" and abs(own) >= 1.5 and best * own > 0 and abs(best) >= abs(own) / 2:
        return "ok", f"Moved with NIFTY or its sector: {text}", src
    if abs(own - best) >= 5:
        return "warn", f"Moved much more than NIFTY and its sector: {text}", src
    return "none", text, src


def _rebalances(p, symbol, day, in_fo) -> tuple:
    """(index changes that day, what could not be checked, source URLs)"""
    from app.ingest import rebalances
    data, found, notes, urls = rebalances.load(p.data_dir), [], [], []
    for name, label in (("nse_indices", "NIFTY index changes"), ("msci", "MSCI reviews")):
        meta = data["sources"].get(name) or {}
        if not meta.get("fetched_at") or day.isoformat() < meta["covers_from"]:
            notes.append(f"{label}: not checked.")
            continue
        if name == "nse_indices" and day.isoformat() > meta["fetched_at"]:
            notes.append(f"{label}: checked up to {date.fromisoformat(meta['fetched_at']):%d %b}.")
        for c in data["changes"]:
            # shortcut: MSCI's India members aren't stored, so its days count for every F&O stock; store them if that misleads
            if c["source"] == name and c["day"] == day.isoformat() and (symbol in c["symbols"] if name == "nse_indices" else in_fo):
                found.append("MSCI index review day" if name == "msci" else f"NIFTY index change ({c['title']})")
                urls.append(c["url"])
    return found, notes, urls


def _events(p, symbol, day, is_index):
    from app.detection.fyers_adapters import FUTURES_ROOT
    src = "NSE F&O bhavcopy, NSE Indices and MSCI notices"
    ms, sym = p.market_store, FUTURES_ROOT.get(symbol, symbol)
    days = ms.dates("fo_bhavcopy")
    if day not in days:
        return "none", "No F&O file stored for this day.", src
    i = days.index(day)
    def traded(d):
        df = ms.read("fo_bhavcopy", d, d, columns=["symbol", "expiry"])
        return df[df["symbol"] == sym]
    now = traded(day)
    changes, notes, urls = _rebalances(p, symbol, day, not now.empty)
    was, will = (not traded(days[max(0, i - 5)]).empty), (not traded(days[min(len(days) - 1, i + 5)]).empty)
    found = []
    if not now.empty and str(now["expiry"].min())[:10] == day.isoformat():
        found.append("F&O expiry day")
    found += changes
    if not now.empty and not was:
        found.append("F&O trading started within 5 trading days")
    if (was or not now.empty) and not will:
        found.append("F&O trading ended within 5 trading days")
    if found:
        return "ok", " ".join([f"{', '.join(found)}.", *notes]), ", ".join([src, *urls])
    return "none", " ".join(["Not traded in F&O." if now.empty else f"None; nearest expiry {str(now['expiry'].min())[:10]}.",
                             *notes]), src


def _largest_client(ms, deals: list, symbol: str, day: date):
    """(client, share of the day's volume) for the client with the largest buys or sells that day; None = no volume."""
    from app.detection.bulk_deal_roundtrip import normalise_client
    cm = ms.read("cm_bhavcopy", day, day, columns=["symbol", "volume"])
    volume = float(cm.loc[cm["symbol"] == symbol, "volume"].sum())
    qty: dict = {}
    for d in deals:
        if d["day"] == day:
            k = (normalise_client(d["client_name"]), str(d["side"]).upper())
            qty[k] = qty.get(k, 0.0) + float(d["quantity"] or 0)
    if not volume or not qty:
        return None
    (client, _side), most = max(qty.items(), key=lambda x: x[1])
    return client, most / volume


def _traders(p, symbol, day, is_index):
    from app.detection import threshold_registry as reg
    from app.detection.bulk_deal_roundtrip import _best_trips, everyday_traders
    from app.services.public_detection_service import _deals
    src = "NSE bulk and block deals"
    ms, need = p.market_store, int(reg.get("bulk_everyday_days"))
    here = [d for d in _deals(ms, day, {}) if d["symbol"] == symbol] if day in ms.dates("cm_bhavcopy") else []
    mine = {trip[2] for trip in _best_trips(here, day, frozenset()).get(symbol, [])}       # the alert's own definition
    if not mine:
        return "none", "No bulk or block deal round trip in this stock that day.", src
    # learn from the latest window that still includes the event day: more days, better list
    deals = _deals(ms, [d for d in ms.dates("cm_bhavcopy") if d >= day][:need][-1], {})
    other = sorted(mine - everyday_traders(deals))
    n = len({d["day"] for d in deals})
    note = "" if n >= need else f" Trader list incomplete ({n}/{need} days)."
    if not other and n < need:
        big = _largest_client(ms, here, symbol, day)
        if big is None or big[1] >= reg.get("bulk_concentration_min_share"):
            why = "The day's volume is not stored." if big is None else f"{big[0]} was {big[1]:.0%} of the day's volume."
            return "unclear", f"Unclear: trader list incomplete ({n}/{need} days). {why}", src
    if not other:
        return "ok", f"Every client that bought and sold it ({len(mine)}) trades many stocks in and out daily.{note}", src
    return "warn", (f"{len(other)} of {len(mine)} clients that bought and sold it are not everyday traders: {', '.join(other[:4])}"
                    f"{' and others' if len(other) > 4 else ''}.{note}"), src


def _delivery(p, symbol, day, is_index):
    src = "NSE delivery file"
    days = [d for d in p.market_store.dates("delivery") if d <= day][-21:]
    if is_index or not days or days[-1] != day:
        return "none", "No delivery data for this day.", src
    df = p.market_store.read("delivery", days[0], day, columns=["symbol", "series", "delivery_pct"])
    mine = df[df["symbol"] == symbol].dropna(subset=["delivery_pct"])
    series = str(mine[mine["date"] == day]["series"].iloc[-1]) if (mine["date"] == day).any() else ""
    if series in ("BE", "BZ"):
        if day not in set(mine["date"]):
            return "none", "No delivery data for this day.", src
        now = float(mine[mine["date"] == day]["delivery_pct"].iloc[-1])
        rule = "trade-for-trade settlement: 100% delivery is mandatory, so lower delivery is unusual"
        return ("ok", f"{now:.0f}% delivered ({rule}).", src) if now >= 99.95 else ("warn", f"{now:.0f}% delivered; {rule}.", src)
    s = mine.groupby("date")["delivery_pct"].last()
    base = s[s.index != day]
    if day not in s.index or len(base) < 5:
        return "none", "Too little delivery history.", src
    now, usual = float(s[day]), float(base.median())
    text = f"{now:.0f}% delivered; usually {usual:.0f}%."
    if now >= usual:
        return "ok", text, src
    return "warn", f"{'Much lower' if now < usual / 2 else 'Lower'} than usual: {text}", src     # a fall is never "ok"


def _surveillance(p, symbol, day, is_index):
    src = "NSE ASM and GSM lists"
    ms = p.market_store
    if is_index or not all(day in ms.dates(n) for n in ("asm", "gsm")):
        return "none", "Doesn't apply to an index." if is_index else "Lists not stored for this day.", src
    on = [f"{n.upper()} ({r['surv_code']})" for n in ("asm", "gsm") for r in ms.read(n, day, day).to_dict("records")
          if r["symbol"] == symbol]
    return ("warn", f"On {' and '.join(on)}.", src) if on else ("ok", "Not on either list.", src)


def _network(p, symbol, day, is_index):
    src = "Network Map (exchange and SEBI disclosures)"
    days = [d for d in p.market_store.dates("network_proximity") if d <= day][-1:]
    if is_index or not days:
        return "none", "Doesn't apply to an index." if is_index else "No network data for this day yet.", src
    df = p.market_store.read("network_proximity", days[0], days[0])
    near = float(df.loc[df["symbol"] == symbol, "proximity"].max() if (df["symbol"] == symbol).any() else 0)
    if not near:
        return "none", "No link to a top cluster or to anyone named in a SEBI order.", src
    return ("warn" if near >= CLOSE else "none",
            f"Linked to a top cluster or to someone named in a SEBI order (closeness {near:.2f} of 1). {DISCLAIMER}", src)


def _fingerprint(p, symbol, day, is_index):
    src = "Fingerprint Library (confirmed SEBI orders and verdicts)"
    days = [d for d in p.market_store.dates("fingerprint_matches") if d <= day][-1:]
    if is_index or not days:
        return "none", "Doesn't apply to an index." if is_index else "No past cases to compare with yet.", src
    df = p.market_store.read("fingerprint_matches", days[0], days[0])
    best = df[df["symbol"] == symbol].head(1).to_dict("records")
    if not best:
        return "none", "Doesn't resemble a past case, or wasn't compared that day.", src
    return ("warn" if best[0]["similarity"] >= CLOSE else "none",
            f"{best[0]['reason']} (Similarity {best[0]['similarity']:.2f} of 1.) {DISCLAIMER}", src)


def _sebi_orders(p, symbol, day, is_index):
    src = "Confirmed SEBI orders"
    links = [] if is_index else p.graph_store.links([f"S:{symbol}"], None, day)
    docs = sorted({(x["day"], x["doc"]) for x in links if x["type"] == ORDER}, reverse=True)
    if not docs:
        return "none", "Doesn't apply to an index." if is_index else "No confirmed SEBI order is about this stock.", src
    return "warn", f"An earlier SEBI order is about this stock: {docs[0][1]}.", src


CHECKS = {"news": _news, "actions": _actions, "market": _market, "events": _events, "traders": _traders,
          "delivery": _delivery, "surveillance": _surveillance, "network": _network, "fingerprint": _fingerprint, "sebi": _sebi_orders}


def _after_hours(alert) -> bool:
    """A basis alert detected while the cash market was closed compared prices from different times."""
    from app.detection.fyers_adapters import in_continuous_session
    return alert.pattern_type == "basis_distortion" and not in_continuous_session(
        alert.detected_at + timedelta(hours=5, minutes=30))


def _suggest(pattern: str, checks: list, after_hours: bool) -> str:
    if after_hours:
        return ("Suggested: likely innocent because the futures and cash prices were taken at different times "
                "(the cash market was closed).")
    unclear = next((c for c in checks if c["status"] == "unclear"), None)
    if unclear and pattern == "bulk_deal_roundtrip":
        return unclear["text"]
    why = [c for c in checks if c["status"] == "ok" and pattern in EXPLAINS.get(c["key"], ())]
    keys, ignore = {c["key"] for c in why}, {"network", "fingerprint", "sebi"}       # an association is never a reason by itself
    if keys & {"news", "actions"}:
        ignore |= {"market"}                          # the news explains the move
    if "traders" in keys:
        ignore |= {"market", "delivery"}              # everyday traders always lower the delivery share
    if pattern != "bulk_deal_roundtrip":
        ignore |= {"traders"}
    warn = [c for c in checks if c["status"] == "warn" and c["key"] not in ignore]
    if why and not warn:
        return "Suggested: likely innocent because: " + " ".join(c["text"] for c in why)
    if warn:
        return "No innocent suggestion. Look at: " + ", ".join(c["label"] for c in warn) + "."
    return "No innocent suggestion: these checks found no ordinary explanation."


def context(db, alert_id: str) -> dict:
    """{"checks": [{key, label, status, text, source}], "suggestion"} for one alert. Never raises for a failed check."""
    from app.db.models import Alert, Instrument, InstrumentType
    from app.ingest import rebalances
    from app.nirikshak_ai.schema import is_demo_source
    from app.platform.profile import get_platform
    alert, inst = db.query(Alert, Instrument).join(Instrument, Instrument.id == Alert.instrument_id) \
        .filter(Alert.id == alert_id).one()
    if is_demo_source(alert.source):
        return {"checks": [], "suggestion": "Sample data: there is nothing real to check."}
    p = get_platform()
    day = alert.event_date or (alert.detected_at + timedelta(hours=5, minutes=30)).date()
    key = (alert_id, day, date.today(), *(len(p.market_store.dates(n)) for n in ("cm_bhavcopy", "bulk_deals", "asm", "network_proximity", "fingerprint_matches")),
           json.dumps(rebalances.load(p.data_dir)["sources"]))
    if key in _results:
        return _results[key]
    is_index = inst.instrument_type == InstrumentType.INDEX
    checks, complete = [], True
    for k, fn in CHECKS.items():
        try:
            status, text, source = fn(p, inst.symbol, day, is_index)
        except Exception as e:
            logger.warning("Context check %s failed for %s on %s: %s", k, inst.symbol, day, e)
            status, text, source, complete = "none", "Could not be checked right now.", "unavailable", False
        checks.append({"key": k, "label": LABELS[k], "status": status, "text": text, "source": source})
    by_key = {c["key"]: c for c in checks}
    if by_key["actions"]["status"] == "ok":          # a bonus or split makes the raw move meaningless
        by_key["market"].update(status="none", text="Not comparable: the price changed because of the corporate action.")
    out = {"checks": checks, "suggestion": _suggest(alert.pattern_type, checks, _after_hours(alert))}
    if complete:
        if len(_results) >= MAX_RESULTS:
            _results.clear()
        _results[key] = out
    return out
