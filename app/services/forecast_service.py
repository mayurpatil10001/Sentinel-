"""
Daily risk forecast → dataset `forecast`, which is also the ledger: a forecast is stored once, on its own day, and never
changed. It is scored only after its 30 or 90 days have passed, against confirmed verdicts and SEBI orders.
shortcut: market cap, free float and pledges are not stored; turnover stands in for size
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy.orm import Session

from app.db.models import Alert, Case, Instrument, NetworkCluster, NetworkDay, SebiOrder, SebiOrderReview, Verdict
from app.nirikshak_ai import forecast as fc
from app.nirikshak_ai.schema import is_demo_source

DATASET = "forecast"
EVERY = 5                                    # forecasts of neighbouring days are near-copies: one in five is scored and learned from
RECENT, ALERT_DAYS = timedelta(days=60), timedelta(days=180)
MARKUP = 2                                   # pump_lifecycle.STATES index


def config() -> dict:
    from app.services.verdict_service import config as all_config
    return all_config()["forecast"]


# ── labels ───────────────────────────────────────────────────────────────────
def events(db: Session, known_by: date) -> list[dict]:
    """Confirmed cases a person had decided by `known_by`: stock, day it began, weight."""
    out = {}
    for a_source, symbol, day, at in (db.query(Alert.source, Instrument.symbol, Case.event_date, Verdict.created_at).select_from(Case)
                                      .join(Alert, Alert.id == Case.alert_id).join(Instrument, Instrument.id == Case.instrument_id)
                                      .join(Verdict, Verdict.id == Case.verdict_id)
                                      .filter(Case.label == "confirmed_manipulation", Verdict.source == "analyst", Case.event_date.isnot(None))):
        if at.date() <= known_by and not is_demo_source(a_source):
            out[symbol, day] = 1.0
    for r in db.query(SebiOrderReview).join(SebiOrder, SebiOrder.id == SebiOrderReview.order_id).filter(SebiOrderReview.decision == "confirmed"):
        if r.created_at.date() <= known_by and r.fields["outcome"] == "confirmed" and r.fields["symbol"]:
            out[r.fields["symbol"], date.fromisoformat(r.fields["period_start"])] = 3.0
    return [{"symbol": s, "day": d, "weight": w} for (s, d), w in sorted(out.items())]


def resolved_days(ms, day: date, horizon: int) -> list[date]:
    """Forecast days whose horizon is over by `day`."""
    return [d for d in ms.dates(DATASET)[::EVERY] if d + timedelta(days=horizon) <= day]


def outcomes(found: list[dict], made: date, horizon: int) -> dict[str, float]:
    """{stock: weight} for the stocks whose case began within the horizon after the forecast was made."""
    out: dict[str, float] = {}
    for e in found:
        if made < e["day"] <= made + timedelta(days=horizon):
            out[e["symbol"]] = max(e["weight"], out.get(e["symbol"], 0.0))
    return out


def positives(found: list[dict], days: list[date], horizon: int) -> int:
    """Distinct confirmed cases a finished forecast could have seen coming."""
    return sum(any(d < e["day"] <= d + timedelta(days=horizon) for d in days) for e in found)


def _listed(ms, lo: date, hi: date) -> set:
    return set().union(*(ms.read(ds, lo, hi, columns=["symbol"])["symbol"] for ds in ("asm", "gsm")))


def _band_cuts(ms, lo: date, hi: date) -> set:
    df = ms.read("price_bands", lo, hi, columns=["symbol", "band_from_pct", "band_to_pct"])
    return set(df[df["band_to_pct"] < df["band_from_pct"]]["symbol"]) if len(df) else set()


def weak_outcomes(ms, made: date, horizon: int):
    """Stocks that joined ASM/GSM, had a price-band cut or went into a pump's markup; None when the lists weren't stored."""
    first, end = made + timedelta(days=1), made + timedelta(days=horizon)
    lists = sorted({*ms.dates("asm"), *ms.dates("gsm")})
    before = [d for d in lists if d <= made][-1:]
    if not before or not any(first <= d <= end for d in lists):
        return None
    pump = ms.read(DATASET, made, end, columns=["symbol", "pump"])
    old = set(pump[(pump["date"] == made) & (pump["pump"] == MARKUP)]["symbol"])
    return (_listed(ms, first, end) - _listed(ms, before[0], before[0])) | _band_cuts(ms, first, end) | (set(pump[pump["pump"] == MARKUP]["symbol"]) - old)


# ── features: only what was known on that day ────────────────────────────────
def _by_symbol(df: pd.DataFrame, column: str) -> pd.Series:
    return df.drop_duplicates("symbol", keep="last").set_index("symbol")[column].astype(float) if len(df) else pd.Series(dtype=float)


def features(platform, db: Session, day: date, found: list[dict]) -> pd.DataFrame:
    ms = platform.market_store
    days = [d for d in ms.dates("cm_bhavcopy") if d <= day][-20:]
    if not days or days[-1] != day:
        return pd.DataFrame(columns=list(fc.FEATURES))
    cm = ms.read("cm_bhavcopy", days[0], day, columns=["symbol", "isin", "turnover", "volume"])
    cm = cm[(cm["volume"] > 0) & ~cm["isin"].str.startswith("INF")]                  # INF… = ETF and fund units
    g = cm.groupby("symbol")["turnover"]
    df = pd.DataFrame(index=sorted(set(cm[cm["date"] == day]["symbol"])), columns=list(fc.FEATURES), dtype=float)
    df["low_turnover"] = 1 - g.median().reindex(df.index).rank(pct=True)
    df["no_trade_days"] = 1 - g.count() / len(days)
    dl = ms.read("delivery", days[0], day, columns=["symbol", "delivery_pct"])
    if len(dl):
        df["low_delivery"] = 1 - dl.astype({"delivery_pct": float}).groupby("symbol")["delivery_pct"].median().reindex(df.index).rank(pct=True)
    sh = ms.read("shareholders", None, day, columns=["symbol", "quarter_end", "promoter", "pct"])
    if len(sh):
        sh = sh[sh["date"] == sh.groupby(["symbol", "quarter_end"])["date"].transform("max")]            # a corrected filing replaces the first one
        sh = sh[sh["promoter"].astype(bool)].astype({"pct": float}).groupby(["symbol", "quarter_end"])["pct"].sum().clip(0, 100).groupby("symbol")
        df["promoter_holding"] = sh.last() / 100
        df["promoter_fell"] = ((sh.nth(-2).droplevel(1) - sh.last()) / 10).clip(0, 1)
    lists = {ds: [d for d in ms.dates(ds) if d <= day][-1:] for ds in ("asm", "gsm")}
    if any(lists.values()):
        now = set().union(*(ms.read(ds, d[0], d[0], columns=["symbol"])["symbol"] for ds, d in lists.items() if d))
        df["on_list"] = df.index.isin(now).astype(float)
        df["left_list"] = df.index.isin(_listed(ms, day - RECENT, day) - now).astype(float)
    if [d for d in ms.dates("price_bands") if day - RECENT <= d <= day]:
        df["band_cut"] = df.index.isin(_band_cuts(ms, day - RECENT, day)).astype(float)
    alerts = pd.Series([s for s, src, at in db.query(Instrument.symbol, Alert.source, Alert.detected_at).join(Alert, Alert.instrument_id == Instrument.id)
                        .filter(Alert.event_date > day - ALERT_DAYS, Alert.event_date <= day) if at and at.date() <= day and not is_demo_source(src)], dtype=object).value_counts()
    df["past_alerts"] = (alerts.reindex(df.index).fillna(0) / 5).clip(0, 1).astype(float)
    df["past_confirmed"] = df.index.isin({e["symbol"] for e in found if e["day"] <= day}).astype(float)
    if day in ms.dates("network_proximity"):
        df["network"] = _by_symbol(ms.read("network_proximity", day, day), "proximity").reindex(df.index).fillna(0.0)
        if day == max((d for (d,) in db.query(NetworkDay.day)), default=None):       # the clusters are today's, not an older day's
            linked: dict[str, int] = {}
            for c in db.query(NetworkCluster).order_by(NetworkCluster.score.desc(), NetworkCluster.id).limit(config()["clusters"]):
                for s in c.data["stock_names"]:
                    linked[s] = linked.get(s, 0) + len(c.data["members"])
            df["linked_entities"] = (pd.Series(linked, dtype=float).reindex(df.index).fillna(0.0) / 10).clip(0, 1)
    if day in ms.dates("fingerprint_matches"):
        m = ms.read("fingerprint_matches", day, day, columns=["symbol", "similarity", "rank"])
        df["fingerprint"] = _by_symbol(m[m["rank"] == 1], "similarity")
    res = ms.read("residuals", days[0], day, columns=["symbol", "log_return_pz", "regime"])
    if len(res):
        df["peer_return"] = res.groupby("symbol")["log_return_pz"].sum().reindex(df.index).rank(pct=True)
        df["volatile_market"] = float((res[res["date"] == day]["regime"] == "volatile").any())
    return df


# ── daily step ───────────────────────────────────────────────────────────────
def _training_days(ms, days: list[date], answer) -> list:
    out = []
    for d in days:
        y = answer(d)
        if y is None:
            continue
        df = ms.read(DATASET, d, d, columns=["symbol", *fc.FEATURES])
        w = df["symbol"].map(y).astype(float)
        out.append((d.toordinal(), df[list(fc.FEATURES)].to_numpy(dtype=float), w.notna().astype(int).to_numpy(), w.fillna(1.0).to_numpy()))
    return out


def model(platform, day: date, horizon: int, found: list[dict]) -> dict:
    """The model set forecast_30d / forecast_90d, trained again when there is something new to learn from."""
    ms, name = platform.market_store, f"forecast_{horizon}d"
    days = resolved_days(ms, day, horizon)
    n = positives(found, days, horizon)
    if n < fc.NEEDED:
        return {"positives": n}
    key = [days[-1].isoformat(), [[e["symbol"], e["day"].isoformat(), e["weight"]] for e in found]]
    state = platform.model_store.load(name)
    if not state or state["key"] != key:
        days = days[-config()["training_days"]:]
        weak = _training_days(ms, days, lambda d: None if (s := weak_outcomes(ms, d, horizon)) is None else dict.fromkeys(s, 1.0))
        state = {"key": key, "strong": fc.train(_training_days(ms, days, lambda d: outcomes(found, d, horizon))),
                 "weak": fc.train(weak) if any(y.any() for _, _, y, _ in weak) else None}
        platform.model_store.save(name, state, meta={"day": day.isoformat(), "positives": n})
    return {"positives": n, **state}


def label(n: int) -> str:
    return f"Rule-based risk index — model not yet trained ({n}/{fc.NEEDED} resolved)" if n < fc.NEEDED else f"Model trained on {n} confirmed cases"


def run_day(platform, db: Session, day: date) -> tuple[dict, dict]:
    ms = platform.market_store
    found = events(db, day)
    df = features(platform, db, day, found)
    if df.empty:
        return {}, {"stocks": 0, "label": "", "top": []}
    x = df.to_numpy(dtype=float)
    index, share = fc.rule_index(x, config()["weights"])
    out = df.assign(symbol=df.index, risk_index=index, drivers=fc.drivers(share))
    n = {}
    for h in fc.HORIZONS:
        m = model(platform, day, h, found)
        n[h], strong = m["positives"], m.get("strong")
        p, push = fc.predict(strong, x) if strong else (index, share)
        out[f"risk_{h}d"], out[f"trained_{h}d"] = p, bool(strong)
        out[f"weak_{h}d"] = fc.predict(m["weak"], x)[0] if m.get("weak") else np.nan
        if h == 30:
            out["drivers"] = fc.drivers(push)
    out["rank_30d"] = out["risk_30d"].rank(pct=True)                                  # same scale before and after the model takes over
    from app.detection.pump_lifecycle import STATES
    from app.services.public_detection_service import PUMP_KB
    pumps = (platform.model_store.load(PUMP_KB) or {}).get("instruments", {})
    out["pump"] = [STATES.index(pumps[s]["state"]) if s in pumps else 0 for s in out["symbol"]]
    ms.write(DATASET, day, out.reset_index(drop=True))
    top = out.sort_values(["risk_30d", "symbol"], ascending=[False, True]).head(25)
    return dict(zip(out["symbol"], out["rank_30d"])), {"stocks": len(out), "label": label(n[30]), "top": top[["symbol", "risk_30d", "drivers"]].to_dict("records")}


def generate_latest(db: Session) -> str:
    """Forecast for the newest day with a stored CM bhavcopy, without running the rest of the daily cycle."""
    from app.platform.profile import get_platform
    platform = get_platform()
    days = platform.market_store.dates("cm_bhavcopy")
    if not days:
        raise ValueError("No end-of-day data is stored yet.")
    _prior, summary = run_day(platform, db, days[-1])
    return f"Forecast for {days[-1]:%d %b %Y}: {summary['stocks']:,} stocks."


# ── what the desktop shows ───────────────────────────────────────────────────
def track_record(platform, db: Session, day: date, horizon: int) -> dict:
    """How finished forecasts turned out. The index isn't a probability, so only the model's own forecasts get a Brier score."""
    ms, found = platform.market_store, events(db, day)
    days = resolved_days(ms, day, horizon)
    ps, ys, hits = [], [], []
    for d in days:
        df = ms.read(DATASET, d, d, columns=["symbol", f"risk_{horizon}d", f"trained_{horizon}d"])
        y = df["symbol"].isin(outcomes(found, d, horizon)).to_numpy(dtype=float)
        p = df[f"risk_{horizon}d"].to_numpy(dtype=float)
        hits.append(float(y[np.argsort(-p, kind="stable")[:50]].mean()))
        if df[f"trained_{horizon}d"].any():
            ps.append(p)
            ys.append(y)
    out = {"days": len(days), "positives": positives(found, days, horizon), "precision_at_50": float(np.mean(hits)) if hits else None, "curve": []}
    return {**out, **(fc.scores(np.concatenate(ps), np.concatenate(ys)) if ps else {})}


def overview(db: Session) -> dict:
    """The latest forecast, with each stock's industry and size group."""
    from app.platform.profile import get_platform
    from app.services import context_service
    platform = get_platform()
    ms = platform.market_store
    today = platform.clock.today_ist()
    record = {h: track_record(platform, db, today, h) for h in fc.HORIZONS}
    out = {"day": None, "rows": [], "record": record, "label": label(record[30]["positives"])}
    if not ms.dates(DATASET):
        return out
    day = ms.dates(DATASET)[-1]
    df = ms.read(DATASET, day, day)
    sectors = context_service.industries(platform)
    df["sector"] = df["symbol"].map(sectors).fillna("Not in NSE's industry list")
    df["size"] = np.where(df["low_turnover"] < 1 / 3, "Large", np.where(df["low_turnover"] < 2 / 3, "Medium", "Small"))
    cols = ["symbol", "sector", "size", "risk_30d", "risk_90d", "weak_30d", "drivers"]
    rows = df.sort_values(["risk_30d", "symbol"], ascending=[False, True])[cols].astype(object)
    trained = bool(df["trained_30d"].any())
    return {**out, "day": day.isoformat(), "rows": rows.where(rows.notna(), None).to_dict("records"), "trained": trained}
