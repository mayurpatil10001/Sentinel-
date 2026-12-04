"""
Fingerprint library: what past cases looked like (confirmed SEBI orders and confirmed verdicts), and which stocks look
similar today. The library is derived: rebuild() makes the same one from the decisions and the stored prices.

Prices of old SEBI cases are kept apart in <data_dir>/cases, so detectors and the daily models never see those days.
shortcut: market cap, free float, pledge and sector are not stored, so the profile uses turnover, price, volatility,
delivery % and promoter %; add them if such a dataset is ingested
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from app.db.models import Alert, Case, Fingerprint, Instrument, KbVersion, SebiOrder, SebiOrderReview, Verdict
from app.detection import near_miss, pump_lifecycle
from app.nirikshak_ai.fingerprints import match
from app.nirikshak_ai.network import DISCLAIMER
from app.nirikshak_ai.normality.cusum import NAMES as CUSUM
from app.services import network_service, normality_service

logger = logging.getLogger(__name__)
RESIDUALS = ["log_return_pz", "log_volume_pz", "delivery_pct_pz", *CUSUM]          # then: circuit hits, pump state
DATASET, EVENT = "fingerprint_matches", "fingerprint_weights"
AROUND = timedelta(days=60)                  # prices read before and after a SEBI case's period
VERDICT_DAYS, RECENT_DAYS, MIN_DAYS = 60, 60, 8
LINK_DAYS = 365
MIN_VERDICTS, MATCH_AGE = 30, timedelta(days=7)
CHUNK = 20
SHOWN = 0.5                                  # weaker likenesses stay out of the briefing


# ── one stock's daily sequence ───────────────────────────────────────────────
def _stored_rows(ms, symbols: set, start: date, end: date) -> pd.DataFrame:
    days, parts = [d for d in ms.dates("residuals") if start <= d <= end], []
    for i in range(0, len(days), CHUNK):                                            # never the whole market for a whole year at once
        a, b = days[i], days[min(i + CHUNK, len(days)) - 1]
        res = ms.read("residuals", a, b, columns=["symbol", *RESIDUALS])
        cm = ms.read("cm_bhavcopy", a, b, columns=["symbol", "close", "high", "low", "turnover"])
        parts.append(res[res["symbol"].isin(symbols)].merge(cm[cm["symbol"].isin(symbols)], on=["symbol", "date"]))
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=["symbol"])


def _case_store(platform) -> SimpleNamespace:
    """A separate small platform for old cases' prices."""
    from app.platform.adapters.laptop.market_store import ParquetMarketStore
    root = Path(platform.data_dir) / "cases"
    return SimpleNamespace(data_dir=str(root), market_store=ParquetMarketStore(str(root / "market")), clock=platform.clock)


def _replayed_rows(platform, ms, symbol: str, start: date, end: date) -> pd.DataFrame:
    """Residuals of one stock from a fresh L1 model that learns the case's own days first."""
    from app.nirikshak_ai.normality import NormalityEngine
    engine, rows = NormalityEngine(calendar=normality_service.calendar_config(platform.data_dir)), []
    for d in [d for d in ms.dates("cm_bhavcopy") if start - AROUND <= d <= end]:
        dd = normality_service.build_day_data(ms, d)
        r = engine.step(dd)
        if d >= start and symbol in r.symbols:
            i = r.symbols.index(symbol)
            one = normality_service.residual_frame(r, dd.close).iloc[i][["symbol", *RESIDUALS]].to_dict()
            rows.append({**one, "date": d, "close": dd.close[i], "high": dd.high[i], "low": dd.low[i], "turnover": dd.turnover[i]})
    return pd.DataFrame(rows, columns=["symbol", *RESIDUALS, "date", "close", "high", "low", "turnover"])


def _sequence(rows: pd.DataFrame) -> tuple[list, int]:
    """One stock's rows → (days × channels, first day of the pump now in progress; the last 20 days when there is none)."""
    rows = rows.sort_values("date")
    ret = rows["close"].astype(float).pct_change() * 100
    turnover = float(rows["turnover"].median()) / 1e7
    state, out, start = pump_lifecycle.new_state(), [], None
    with near_miss.capture():                                                       # replayed checks are not near-misses
        for r, pct in zip(rows.to_dict("records"), ret):
            state, _ = pump_lifecycle.step(r["symbol"], state, {**r, "day": r["date"], "ret_pct": pct}, turnover)
            today, phase = state["recent"][-1], pump_lifecycle.STATES.index(state["state"])
            start = None if phase == 0 else len(out) if start is None else start
            out.append([*(round(float(r[c]), 4) if pd.notna(r[c]) else 0.0 for c in RESIDUALS), float(today["uc"]) - float(today["lc"]), float(phase)])
    first = max(0, len(out) - 20) if start is None else start
    return out, max(0, min(first, len(out) - MIN_DAYS))


def _profiles(ms, day: date) -> dict[str, dict]:
    """Each stock's traits that day, ranked against the whole market from -1 to 1."""
    days = [d for d in ms.dates("cm_bhavcopy") if d <= day][-20:]
    if not days:
        return {}
    cm = ms.read("cm_bhavcopy", days[0], days[-1], columns=["symbol", "close", "turnover"]).sort_values(["symbol", "date"])
    dl = ms.read("delivery", days[0], days[-1], columns=["symbol", "delivery_pct"])
    cm["ret"] = cm.groupby("symbol")["close"].pct_change()
    g = cm.groupby("symbol")
    df = pd.DataFrame({"turnover": g["turnover"].median(), "price": g["close"].last(), "volatility": g["ret"].std()})
    df["delivery"] = dl.astype({"delivery_pct": float}).groupby("symbol")["delivery_pct"].median().reindex(df.index)
    df = df.rank(pct=True) * 2 - 1
    sh = ms.read("shareholders", None, day, columns=["symbol", "quarter_end", "promoter", "pct"])
    if not sh.empty:
        sh = sh[sh["quarter_end"] == sh.groupby("symbol")["quarter_end"].transform("max")]
        sh = sh[sh["promoter"].astype(bool)].groupby("symbol")["pct"].sum().clip(0, 100)
        df["promoter"] = (sh.astype(float) / 50 - 1).reindex(df.index)
    return {s: {k: None if pd.isna(v) else round(float(v), 4) for k, v in r.items()} for s, r in df.to_dict("index").items()}


def _rotation(edges: list[dict], entities: set) -> list[str]:
    """How quickly the same entities moved from stock to stock: one letter per next stock (a ≤ 5 days, b ≤ 20, c later)."""
    first: dict[str, date] = {}
    for e in edges:
        if e["entity"] in entities and e["type"] == "traded_in" and e["hub"].startswith("S:"):
            first[e["hub"]] = min(e["day"], first.get(e["hub"], e["day"]))
    days = sorted(first.values())
    gaps = [(b - a).days for a, b in zip(days, days[1:])][:20]
    return ["a" if g <= 5 else "b" if g <= 20 else "c" for g in gaps]


# ── library ──────────────────────────────────────────────────────────────────
def _sources(db: Session) -> dict[str, dict]:
    """Every confirmed case: SEBI orders a person confirmed, and alerts confirmed as manipulation by an analyst."""
    out = {}
    for r, o in db.query(SebiOrderReview, SebiOrder).join(SebiOrder, SebiOrder.id == SebiOrderReview.order_id).filter(SebiOrderReview.decision == "confirmed"):
        f = r.fields
        if f["outcome"] == "confirmed":
            out[f"sebi:{o.id}"] = {"label": f"SEBI order {f['order_ref']}", "symbol": f["symbol"], "kind": f["kind"], "url": o.url,
                                   "start": date.fromisoformat(f["period_start"]), "end": date.fromisoformat(f["period_end"]), "known_on": o.order_date}
    for c, symbol in (db.query(Case, Instrument.symbol).join(Instrument, Instrument.id == Case.instrument_id)
                      .join(Verdict, Verdict.id == Case.verdict_id)
                      .filter(Case.label == "confirmed_manipulation", Verdict.source == "analyst", Case.event_date.isnot(None))):
        out[f"verdict:{c.alert_id}"] = {"label": f"Confirmed alert {symbol} {c.event_date:%d %b %Y}", "symbol": symbol, "kind": c.pattern_type, "url": "",
                                        "start": c.event_date - timedelta(days=VERDICT_DAYS), "end": c.event_date, "known_on": c.event_date}
    return out


def _fill(platform, db: Session, f: Fingerprint, replay: bool) -> None:
    """Add the sequence, profile, rotation and entities once the prices are there."""
    from app.services.sebi_order_service import noticee_mentions
    ms, sebi = platform.market_store, f.ref.startswith("sebi:")
    until = f.end + AROUND if sebi else f.end                                       # the collapse comes after SEBI's period
    stored = ms.dates("residuals")
    rows, profiles = [], {}
    if not f.symbol:
        f.status = "no_price_data"
        return
    if stored and stored[0] <= f.start:
        rows, profiles = _stored_rows(ms, {f.symbol}, f.start, until), _profiles(ms, f.start)
    elif replay:
        old = _case_store(platform).market_store
        try:
            rows, profiles = _replayed_rows(platform, old, f.symbol, f.start, until), _profiles(old, f.start)
        finally:
            old.close()
    if len(rows) < MIN_DAYS:
        f.status = "no_price_data" if replay or (stored and stored[0] <= f.start) else "needs_prices"
        return
    g = network_service.graph(platform, db, until)
    edges = g.edges(hubs=[f"S:{f.symbol}"])
    if sebi:
        mentions = noticee_mentions(db, int(f.ref[5:]))
    else:
        mentions = sorted({int(e["src"][2:]) for e in edges if e["day"] >= f.start})
    ents = {g.of[m] for m in mentions if m in g.of} - g.everyday
    f.data = {"seq": _sequence(rows)[0], "profile": profiles.get(f.symbol, {}), "mentions": mentions,
              "rotation": _rotation([e for e in g.edges(entities=ents) if f.start <= e["day"] <= until], ents) if ents else []}
    f.status = "confirmed"


def sync_library(platform, db: Session, replay: bool = False) -> int:
    """Add new cases, drop withdrawn ones, and fill those whose prices have arrived. Returns how many are ready."""
    want, have = _sources(db), {f.ref: f for f in db.query(Fingerprint)}
    for ref in have.keys() - want.keys():
        db.delete(have[ref])                                                        # the verdict was changed; its log is kept
    for ref, w in sorted(want.items()):
        f = have.get(ref)
        if f is None:
            f = Fingerprint(ref=ref, status="needs_prices", data={}, **w)
            db.add(f)
        if f.status == "needs_prices":
            _fill(platform, db, f, replay)
    db.commit()
    return db.query(Fingerprint).filter_by(status="confirmed").count()


def rebuild(platform, db: Session) -> int:
    """Manual: the whole library again, from the decisions and the stored prices."""
    network_service.refuse_in_market_hours("The library can't be rebuilt")
    db.query(Fingerprint).delete()
    db.commit()
    return sync_library(platform, db, replay=True)


def _add_special_series(ms, symbol: str) -> None:
    """Stocks moved to trade-to-trade or SME series are missing from the stored price file; the delivery file has their closing prices."""
    for d in ms.dates("delivery"):
        cm, dl = ms.read("cm_bhavcopy", d, d), ms.read("delivery", d, d)
        row = dl[dl["symbol"] == symbol].head(1)
        if len(cm) and len(row) and symbol not in set(cm["symbol"]):
            r = row.iloc[0]
            one = {"symbol": symbol, "series": r["series"], **dict.fromkeys(("open", "high", "low", "close"), r["close"]), "volume": r["volume"], "turnover": r["turnover_lacs"] * 1e5}
            ms.write("cm_bhavcopy", d, pd.concat([cm, pd.DataFrame([one])], ignore_index=True))


def fetch_prices(platform, db: Session, ref: str, fetcher=None) -> dict:
    """Manual: download the prices of one old case (its period and 60 days either side), then make its fingerprint."""
    from app.ingest.backfill import run_backfill
    network_service.refuse_in_market_hours("Old prices can't be downloaded")
    f = db.get(Fingerprint, ref)
    store = _case_store(platform)
    try:
        done = run_backfill(store, f.start - AROUND, min(f.end + AROUND, platform.clock.today_ist()), ["cm_bhavcopy", "delivery"], fetcher)
        _add_special_series(store.market_store, f.symbol)
    finally:
        store.market_store.close()
    if any(done.get(s, {}).get("refused") for s in ("cm_bhavcopy", "delivery")):
        return {"status": f.status, "message": "NSE refused a request. What was downloaded is kept; try again later."}
    _fill(platform, db, f, replay=True)
    db.commit()
    return {"status": f.status, "message": "Ready." if f.status == "confirmed" else "NSE has no prices for this stock in that period."}


# ── daily matching ───────────────────────────────────────────────────────────
def _candidates(platform, db: Session) -> set[str]:
    """Stocks with an open alert, or with a pump in progress."""
    from app.nirikshak_ai.schema import is_demo_source
    from app.services.public_detection_service import PUMP_KB
    out = {s for s, src in db.query(Instrument.symbol, Alert.source).join(Alert, Alert.instrument_id == Instrument.id)
           .filter(Alert.status != "closed").distinct() if not is_demo_source(src)}
    states = (platform.model_store.load(PUMP_KB) or {}).get("instruments", {})
    return out | {s for s, st in states.items() if st["state"] != "dormant"}


def weights(db: Session) -> dict:
    """Learned weights if there are any, else the ones in config/nirikshak_ai.yaml."""
    from app.services.verdict_service import config
    ev = db.query(KbVersion).filter_by(event_type=EVENT).order_by(KbVersion.version.desc()).first()
    return ev.payload["weights"] if ev else {**match.WEIGHTS, **(config().get("fingerprints") or {})}


def learn_weights(platform, db: Session) -> Optional[dict]:
    """With 30 verdicts on stocks that had a match, learn how much each part counts. Every change is a KB event."""
    from app.nirikshak_ai.learners import OnlineLogistic
    from app.services import ai_service
    days, x, y = platform.market_store.dates(DATASET), [], []
    for c, symbol in (db.query(Case, Instrument.symbol).join(Instrument, Instrument.id == Case.instrument_id)
                      .filter(Case.label.in_(("confirmed_manipulation", "false_positive")), Case.event_date.isnot(None)).order_by(Case.event_date, Case.alert_id)):
        before = [d for d in days if c.event_date - MATCH_AGE <= d < c.event_date][-1:]
        rows = platform.market_store.read(DATASET, before[0], before[0]) if before else pd.DataFrame(columns=["symbol"])
        rows = rows[rows["symbol"] == symbol]
        if len(rows):
            x.append([float(v) if pd.notna(v) else np.nan for v in rows.iloc[0][list(match.PARTS)]])
            y.append(int(c.label == "confirmed_manipulation"))
    last = db.query(KbVersion).filter_by(event_type=EVENT).order_by(KbVersion.version.desc()).first()
    if len(y) < MIN_VERDICTS or len(set(y)) < 2 or (last and last.payload["verdicts"] == len(y)) or ai_service.get_engine(db).frozen:
        return None
    model = OnlineLogistic(len(match.PARTS))
    for a, b in zip(x, y):
        model.update(a, b)
    w = np.clip(model.w, 0, None)
    if not w.sum():
        return None
    old, new = weights(db), {p: round(float(v), 4) for p, v in zip(match.PARTS, w / w.sum())}
    if new != old:
        ai_service.write_event(db, EVENT, payload={"weights": new, "before": old, "verdicts": len(y)})
    return new


def _reason(m: dict, case: Fingerprint, days: int) -> str:
    p, total = m["parts"], len(case.data["seq"])
    part = "the build-up phase" if m["days"] < total * 0.6 else "most" if m["days"] < total else "the whole"
    out = [f"Trajectory over the last {days} days resembles {part} of {case.label}" if p["shape"] >= 0.4 else f"Some likeness to {case.label}, but not in its trajectory"]
    if p["profile"] is not None:
        out.append("target profile similar" if p["profile"] >= 0.6 else "target profile different")
    out.append("no entity overlap" if not p["entities"] else f"entity overlap {p['entities']:.0%}")
    return "; ".join(out) + "."


def run_day(platform, db: Session, day: date) -> tuple[dict, dict]:
    """The three past cases each candidate stock resembles most → dataset fingerprint_matches."""
    sync_library(platform, db)
    learn_weights(platform, db)
    ms = platform.market_store
    library = db.query(Fingerprint).filter(Fingerprint.status == "confirmed", Fingerprint.known_on < day).order_by(Fingerprint.ref).all()
    out, names = [], _candidates(platform, db) if library else set()
    days = [d for d in ms.dates("residuals") if d <= day][-RECENT_DAYS:]
    if names and days:
        rows, profiles, w = _stored_rows(ms, names, days[0], day), _profiles(ms, day), weights(db)
        g, linked = network_service.graph(platform, db, day), defaultdict(set)
        recent = day - timedelta(days=LINK_DAYS)
        for e in g.edges(hubs=[f"S:{s}" for s in sorted(names)]):
            if e["day"] >= recent:
                linked[e["hub"][2:]].add(e["entity"])
        moves = defaultdict(list)
        for e in g.edges(entities=set().union(*linked.values()) - g.everyday):
            if e["day"] >= recent:
                moves[e["entity"]].append(e)
        cases = [{**f.data, "entities": {g.of[m] for m in f.data["mentions"] if m in g.of}} for f in library]
        for symbol, mine in rows.groupby("symbol", sort=True):
            if len(mine) < MIN_DAYS:
                continue
            seq, start = _sequence(mine)
            since = sorted(mine["date"])[start]
            own = linked[symbol]
            stock = {"seq": seq[start:], "profile": profiles.get(symbol, {}), "entities": own,
                     "rotation": _rotation([e for x in sorted(own - g.everyday) for e in moves[x]], own - g.everyday)}
            usable = [i for i, f in enumerate(library) if f.symbol != symbol or f.end < since]          # never the same event
            for rank, m in enumerate(match.top_matches(stock, [cases[i] for i in usable], g.everyday, w), 1):
                f = library[usable[m["case"]]]
                best = max((p for p in match.PARTS if m["parts"][p] is not None), key=lambda p: w[p] * m["parts"][p])
                out.append({"symbol": symbol, "rank": rank, "similarity": round(m["similarity"], 4), "case_ref": f.ref, "case_label": f.label,
                            "days": len(seq) - start, "case_days": m["days"], "strongest": best, "reason": _reason(m, f, len(seq) - start), **m["parts"]})
    df = pd.DataFrame(out, columns=["symbol", "rank", "similarity", "case_ref", "case_label", "days", "case_days", "strongest", "reason", *match.PARTS])
    ms.write(DATASET, day, df.astype({p: float for p in (*match.PARTS, "similarity")}))
    planted = None
    if library:                                                                      # benchmark (reported only): the first half of a stored case in a quiet stock
        half = {"seq": library[0].data["seq"][:len(library[0].data["seq"]) // 2], "profile": {}, "rotation": [], "entities": set()}
        planted = match.top_matches(half, [{**f.data, "entities": set()} for f in library], set(), weights(db))[0]
        planted = {"found": planted["case"] == 0, "similarity": round(planted["similarity"], 4)}
    best = sorted((r for r in out if r["rank"] == 1), key=lambda r: (-r["similarity"], r["symbol"]))
    return {r["symbol"]: r["similarity"] for r in best}, {"cases": len(library), "stocks": len(best), "replayed_case": planted, "top": [{k: r[k] for k in ("symbol", "similarity", "reason")} for r in best[:5] if r["similarity"] >= SHOWN]}


# ── what the desktop shows ───────────────────────────────────────────────────
def _dna(seq: list) -> list[tuple[str, list]]:
    return [(name, c.tolist()) for name, c in zip(("Return vs peers", "Volume", "Delivery %"), match.resample(seq).T)]


def library(db: Session) -> list[dict]:
    return [{"ref": f.ref, "label": f.label, "symbol": f.symbol or "—", "kind": f.kind or "—", "period": f"{f.start} to {f.end}", "status": f.status, "url": f.url,
             "dna": _dna(f.data["seq"]) if f.data else []} for f in db.query(Fingerprint).order_by(Fingerprint.known_on.desc(), Fingerprint.ref)]


def resembles(db: Session, symbol: str, day: date) -> dict:
    """The cases one stock resembled most on the last matched day up to `day`, with both trajectories."""
    from app.platform.profile import get_platform
    ms = get_platform().market_store
    days = [d for d in ms.dates(DATASET) if d <= day][-1:]
    df = ms.read(DATASET, days[0], days[0]) if days else pd.DataFrame(columns=["symbol"])
    found = df[df["symbol"] == symbol].to_dict("records")
    if not found:
        return {"matches": [], "own": [], "disclaimer": DISCLAIMER}
    stored = [d for d in ms.dates("residuals") if d <= days[0]][-int(found[0]["days"]):]
    own = _stored_rows(ms, {symbol}, stored[0], days[0]).sort_values("date")["log_return_pz"].fillna(0).cumsum().tolist()
    for m in found:
        f = db.get(Fingerprint, m["case_ref"])
        m["path"] = np.cumsum([r[0] for r in f.data["seq"][:int(m["case_days"])]]).tolist() if f else []
    return {"matches": found, "own": own, "day": days[0].isoformat(), "disclaimer": DISCLAIMER}
