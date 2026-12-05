"""
Run the public-data (T1) detectors for one stored trading day.

Reads the MarketStore (cm_bhavcopy, bulk/block deals, announcements) and the
L1 residuals table; keeps the pump-lifecycle state per instrument in the
knowledge base (ModelStore "pump_lifecycle", JSON). Returns signals as plain
dicts; it does not create alerts (the Phase F daily case list does).
"""
from __future__ import annotations

import logging
import math
from datetime import date

import numpy as np
import pandas as pd

from app.detection import pump_lifecycle
from app.detection.near_miss import FRACTION as NEAR_MISS_FRACTION
from app.detection import threshold_registry as reg
from app.detection.bulk_deal_roundtrip import detect_bulk_deal_roundtrips, everyday_traders
from app.detection.circuit_streaks import detect_circuit_streak, upper_circuit_days
from app.detection.pre_announcement import detect_pre_announcement, is_price_sensitive
from app.detection.volume_delivery_divergence import detect_volume_delivery_divergence

PUMP_KB = "pump_lifecycle"
CRORE = 1e7

logger = logging.getLogger(__name__)


def _signal_dict(s) -> dict:
    return {"detector": s.detector, "symbol": s.symbol, "day": s.day.isoformat(), "score": round(s.score, 4),
            "severity": s.severity, "explanation": s.explanation, "evidence": s.evidence}


def _history(ms, day: date, days_back: int) -> pd.DataFrame:
    """CM rows for the last `days_back` stored days up to `day`, with ret_pct and residual columns."""
    stored = [d for d in ms.dates("cm_bhavcopy") if d <= day][-days_back:]
    if not stored:
        return pd.DataFrame()
    cm = ms.read("cm_bhavcopy", stored[0], day, columns=["symbol", "close", "high", "low", "turnover"])
    cm = cm.sort_values(["symbol", "date"])
    cm["ret_pct"] = cm.groupby("symbol")["close"].pct_change() * 100.0
    res = ms.read("residuals", stored[0], day, columns=["symbol", "peer_group", "log_return_pz", "log_volume_pz",
                                                        "delivery_pct_pz", "delivery_pct", "delivery_pct_mu",
                                                        "log_volume", "log_return", "cusum_volume_up",
                                                        "cusum_return_up", "cusum_delivery_down"])
    out = cm.merge(res, on=["symbol", "date"], how="left") if not res.empty else cm
    out["day"] = out["date"]
    return out


def run_public_detectors(platform, day: date) -> dict:
    """The real-day run: near-misses are captured and stored (detector_candidates, source 'eod'); results are
    exactly those of _run."""
    from app.detection import near_miss
    with near_miss.capture() as near:
        out = _run(platform, day)
    out["near_misses"] = _store_near_misses(near)
    return out


def _store_near_misses(near: list) -> int:
    # End-of-day futures settle prices are not a live basis, so a close-but-not-firing basis check means nothing there.
    near = [n for n in near if n["pattern_type"] != "basis_distortion"]
    if not near:
        return 0
    try:
        from app.db.session import SessionLocal
        from app.services import threshold_service
        db = SessionLocal()
        try:
            return threshold_service.log_symbol_near_misses(db, near, source="eod")
        finally:
            db.close()
    except Exception as e:          # near-miss logging must never break the daily cycle
        logger.warning("EOD near-miss logging skipped: %s", e)
        return 0


def _segments(hist: pd.DataFrame) -> dict:
    """Threshold segment per scrip: liquidity bucket of its median daily volume | equity."""
    from app.nirikshak_ai.schema import liquidity_bucket
    from app.services.threshold_service import segment
    if "log_volume" not in hist:
        return {}
    med = hist.groupby("symbol")["log_volume"].median()
    return {sym: segment(liquidity_bucket(math.exp(v)) if pd.notna(v) else None, "equity") for sym, v in med.items()}


def _deals(ms, day: date, seg: dict) -> list:
    """Bulk and block deals of the last `bulk_everyday_days` stored trading days up to `day`."""
    days = [d for d in ms.dates("cm_bhavcopy") if d <= day][-int(reg.get("bulk_everyday_days")):]
    out = []
    for ds in ("bulk_deals", "block_deals"):
        df = ms.read(ds, days[0], day)
        out += [{**r, "day": r["date"], "segment": seg.get(r["symbol"])} for r in df.to_dict("records")]
    return out


def _deal_context(ms, day: date, today: pd.DataFrame, turnover_cr) -> dict:
    """Per stock: the day's volume and price move, median turnover, and the ASM/GSM list it is on (if any)."""
    listed = {}
    for name in ("gsm", "asm"):
        df = ms.read(name, day, day)
        listed.update({s: name.upper() for s in df["symbol"]} if not df.empty else {})
    vol = ms.read("cm_bhavcopy", day, day, columns=["symbol", "volume"]).groupby("symbol")["volume"].sum()
    ok = lambda v: None if v is None or pd.isna(v) else float(v)
    ret = today.drop_duplicates("symbol").set_index("symbol")["ret_pct"]
    return {s: {"volume": ok(vol.get(s)), "ret_pct": ok(ret.get(s)), "median_turnover_cr": ok(turnover_cr.get(s)),
                "surveillance": listed.get(s)} for s in vol.index}


EQUITY_SERIES = ("EQ", "BE", "BZ", "SM", "ST")
OUT_OF_SCOPE = "out of scope: ETF/non-equity"


def out_of_scope(ms, day: date) -> set:
    """
    Symbols that are not company shares on `day`: a non-equity series (InvITs, REITs, bonds, G-secs), or a mutual-fund
    unit's ISIN (INF…: ETFs, index, liquid, gold and silver funds). A missing ISIN is not a reason to exclude.
    """
    days = [d for d in ms.dates("cm_bhavcopy") if d <= day][-1:]
    if not days:
        return set()
    cm = ms.read("cm_bhavcopy", days[0], days[0])
    ok = cm["series"].isin(EQUITY_SERIES) if "series" in cm else pd.Series(True, index=cm.index)
    if "isin" in cm:
        ok &= ~cm["isin"].fillna("").astype(str).str.startswith("INF")
    return set(cm.loc[~ok, "symbol"]) - set(cm.loc[ok, "symbol"])


def _run(platform, day: date) -> dict:
    ms, kb = platform.market_store, platform.model_store
    # Memory: read only what each check needs (the full long history only on announcement days);
    # results are the same as reading the whole long window at once.
    long_n = max(reg.get("preann_estimation_days") + reg.get("preann_window_days") + 1, 25)
    hist = _history(ms, day, reg.get("circuit_streak_window") + 1)
    signals = []
    if hist.empty:
        return {"day": day.isoformat(), "signals": [], "note": "no CM bhavcopy stored for this day"}
    today = hist[hist["date"] == day]
    seg = _segments(hist)
    long_days = [d for d in ms.dates("cm_bhavcopy") if d <= day][-long_n:]
    turnover_cr = (ms.read("cm_bhavcopy", long_days[0], day, columns=["symbol", "turnover"])
                   .groupby("symbol")["turnover"].median() / CRORE)

    # 1. volume–delivery divergence (needs L1 residuals)
    if "log_volume_pz" in today:
        rows = [{**r, "day": day, "volume": math.exp(r["log_volume"]) if pd.notna(r.get("log_volume")) else None,
                 "segment": seg.get(r["symbol"])} for r in today.to_dict("records")]
        signals += detect_volume_delivery_divergence(rows)

    # 2. bulk / block round trips completing today
    deals, context = _deals(ms, day, seg), _deal_context(ms, day, today, turnover_cr)
    trader_days = len({d["day"] for d in deals})
    signals += detect_bulk_deal_roundtrips(deals, day, everyday_traders(deals), context, trader_days)

    # 3. pump lifecycle — state in the KB, stepped once per day
    kb_state = kb.load(PUMP_KB) or {"last_day": None, "instruments": {}}
    if kb_state["last_day"] is None or date.fromisoformat(kb_state["last_day"]) < day:
        inst = kb_state["instruments"]
        for r in today.to_dict("records"):
            st, sig = pump_lifecycle.step(r["symbol"], inst.get(r["symbol"], pump_lifecycle.new_state()),
                                          {**r, "day": day, "segment": seg.get(r["symbol"])},
                                          float(turnover_cr.get(r["symbol"], np.inf)))
            if st["state"] == "dormant" and not any(x["vz"] >= 1 for x in st["recent"]):
                inst.pop(r["symbol"], None)            # keep the KB small: quiet dormant instruments aren't stored
            else:
                inst[r["symbol"]] = st
            if sig:
                signals.append(sig)
        kb.save(PUMP_KB, {"last_day": day.isoformat(), "instruments": inst}, meta={"day": day.isoformat()})

    # 4. circuit streaks vs peers
    window = reg.get("circuit_streak_window")
    recent_days = sorted(hist["date"].unique())[-window:]
    recent = hist[hist["date"].isin(recent_days)]
    uc = {s: len(upper_circuit_days(g.to_dict("records"))) for s, g in recent.groupby("symbol")}
    group_of = today.set_index("symbol")["peer_group"].to_dict() if "peer_group" in today else {}
    for s, n_hits in uc.items():
        if n_hits < NEAR_MISS_FRACTION * reg.get("circuit_streak_min_hits", seg.get(s)):
            continue          # (near-misses still reach the detector, which doesn't fire on them)
        g = group_of.get(s, -1)
        peers = [p for p, pg in group_of.items() if pg == g and p != s] if g is not None and g >= 0 else \
            [p for p in uc if p != s]
        rate = (sum(uc.get(p, 0) for p in peers) / (len(peers) * len(recent_days))) if peers else 0.0
        sig = detect_circuit_streak(s, recent[recent["symbol"] == s].to_dict("records"),
                                    float(turnover_cr.get(s, np.inf)), rate, segment=seg.get(s))
        if sig:
            signals.append(sig)

    # 5. pre-announcement abnormal returns for today's price-sensitive announcements
    ann = ms.read("announcements", day, day)
    if not ann.empty:
        hist = _history(ms, day, long_n)
        rets = hist.pivot_table(index="date", columns="symbol", values="ret_pct") / 100.0
        market = rets.median(axis=1)            # equal-weight proxy: no index file is ingested
        vz = hist.pivot_table(index="date", columns="symbol", values="log_volume_pz") \
            if "log_volume_pz" in hist else pd.DataFrame()
        for sym, g in ann.groupby("symbol"):
            if sym not in rets or not any(is_price_sensitive(c) for c in g["category"]):
                continue
            signals += detect_pre_announcement(
                sym, rets[sym].dropna(), market, vz[sym] if sym in vz else pd.Series(dtype=float),
                [{"day": day, "category": c} for c in g["category"]], segment=seg.get(sym))

    skip = out_of_scope(ms, day)
    return {"day": day.isoformat(), "signals": [_signal_dict(s) for s in signals if s.symbol not in skip],
            "out_of_scope": sum(s.symbol in skip for s in signals)}
