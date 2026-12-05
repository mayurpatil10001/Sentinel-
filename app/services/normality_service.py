"""
L1 normality: build each day's input from the MarketStore, run the engine on
days that passed the L0 gate, store the residuals table and the model state.

    residuals   MarketStore dataset, one partition per day, one row per
                instrument: close, peer_group, regime, calendar_key and for
                every feature f: f, f_mu, f_scale, f_z (own baseline,
                calendar-adjusted), f_pz (vs peers)
    l1_normality  ModelStore entry, JSON state (one version per run)
"""
from __future__ import annotations

import logging
import time
from datetime import date
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import yaml

from app.ingest.quality import learnable_days
from app.ingest.state import IngestState
from app.nirikshak_ai.normality.features import LABELS
from app.nirikshak_ai.normality import FEATURES, DayData, NormalityEngine

logger = logging.getLogger(__name__)
MODEL_NAME = "l1_normality"
DATASET = "residuals"
_CONFIG = Path(__file__).resolve().parents[2] / "config"


def calendar_config(data_dir=None) -> dict:
    """config/calendar.yaml + the downloaded NSE holiday list (if any) for the expiry/pre-holiday keys."""
    from app.ingest import holidays as hol
    cal = yaml.safe_load((_CONFIG / "calendar.yaml").read_text(encoding="utf-8")) or {}
    days = [d.isoformat() for d in hol.holidays(data_dir)] if data_dir is not None else []
    return {**cal, "holidays": days}


def build_day_data(market_store, day: date, sectors: Optional[dict] = None) -> Optional[DayData]:
    cm = market_store.read("cm_bhavcopy", day, day)
    if cm.empty:
        return None
    cm = cm.drop_duplicates("symbol").set_index("symbol")
    symbols = sorted(cm.index)
    dl = market_store.read("delivery", day, day)
    dl = dl[dl["series"] == "EQ"].drop_duplicates("symbol").set_index("symbol") if not dl.empty else dl
    fo = market_store.read("fo_bhavcopy", day, day)
    oi_change = basis = None
    if not fo.empty:
        fut = fo[fo["instrument"] == "STF"].sort_values(["symbol", "expiry"]).drop_duplicates("symbol")
        fut = fut.set_index("symbol")
        with np.errstate(divide="ignore", invalid="ignore"):
            oi_change = (fut["oi_change"] / fut["oi"].where(fut["oi"] > 0)).reindex(symbols).to_numpy(float)
            basis = ((fut["close"] - fut["underlying"]) / fut["underlying"].where(fut["underlying"] > 0)) \
                .reindex(symbols).to_numpy(float)
    col = lambda df, c: df[c].reindex(symbols).to_numpy(float) if c in getattr(df, "columns", []) else None
    return DayData(day, symbols, close=col(cm, "close"), high=col(cm, "high"), low=col(cm, "low"),
                   volume=col(cm, "volume"), turnover=col(cm, "turnover"),
                   delivery_pct=col(dl, "delivery_pct"), oi_change=oi_change, basis=basis,
                   sector=[sectors.get(s) for s in symbols] if sectors else None)


def residual_frame(res, close) -> pd.DataFrame:
    out = {"symbol": res.symbols, "close": np.asarray(close, float), "peer_group": res.peer_group.astype(int),
           "regime": [res.regime] * len(res.symbols), "calendar_key": [res.calendar_key] * len(res.symbols)}
    for j, f in enumerate(FEATURES):
        out[f] = res.values[:, j]
        out[f + "_mu"] = res.baseline[:, j]
        out[f + "_scale"] = res.scale[:, j]
        out[f + "_z"] = res.z[:, j]
        out[f + "_pz"] = res.peer_z[:, j]
        if res.n_obs is not None:
            out[f + "_n"] = res.n_obs[:, j]       # baseline observations before the day (L3 warm-up mask)
    if res.cusum is not None:
        from app.nirikshak_ai.normality.cusum import NAMES
        for j, name in enumerate(NAMES):
            out[name] = res.cusum[:, j]
            out[name + "_n"] = res.cusum_n[:, j]
    return pd.DataFrame(out)


def l3_inputs(df: pd.DataFrame):
    """(x over L3_FEATURES, n_obs) from a stored residuals frame, for anomaly.inputs.prepare."""
    from app.nirikshak_ai.anomaly.inputs import L3_FEATURES
    from app.nirikshak_ai.normality.cusum import NAMES
    cols = [f + "_pz" for f in FEATURES] + list(NAMES)
    ncols = [f + "_n" for f in FEATURES] + [n + "_n" for n in NAMES]
    x = np.column_stack([df[c].to_numpy(float) if c in df else np.full(len(df), np.nan) for c in cols])
    n = np.column_stack([np.nan_to_num(df[c].to_numpy(float), nan=0.0) if c in df else np.zeros(len(df))
                         for c in ncols])
    assert x.shape[1] == len(L3_FEATURES)
    return x, n


def load_engine(model_store, quarantine: bool = True, data_dir=None) -> NormalityEngine:
    eng = NormalityEngine(quarantine_enabled=quarantine, calendar=calendar_config(data_dir))
    st = model_store.load(MODEL_NAME)
    if st is not None:
        eng.load_state_dict(st)
    return eng


def run_normality(platform, start: date, end: date) -> dict:
    """Learn every gate-passed day in [start, end] after the stored state's last day."""
    t0 = time.monotonic()
    eng = load_engine(platform.model_store, data_dir=platform.data_dir)
    days = [d for d in learnable_days(IngestState(platform.data_dir), start, end)
            if eng.last_day is None or d > eng.last_day]
    from app.services.context_service import saved_industries
    done, sectors = 0, saved_industries(platform)
    for d in days:
        dd = build_day_data(platform.market_store, d, sectors)
        if dd is None:
            continue
        platform.market_store.write(DATASET, d, residual_frame(eng.step(dd), dd.close))
        done += 1
    version = None
    if done:
        version = platform.model_store.save(MODEL_NAME, eng.state_dict(),
                                            meta={"last_day": eng.last_day.isoformat(), "days_learned": done})
    secs = round(time.monotonic() - t0, 2)
    logger.info("L1 normality: %d day(s) learned in %.2fs (state version %s)", done, secs, version)
    return {"days_learned": done, "last_day": eng.last_day.isoformat() if eng.last_day else None,
            "state_version": version, "seconds": secs}


def explorer_data(platform, symbol: str, lookback_days: int = 120) -> dict:
    """Everything the Normality Explorer shows for one instrument. Plain lists/dicts only."""
    symbol = symbol.strip().upper()
    days = platform.market_store.dates(DATASET)
    if not days:
        return {"symbol": symbol, "found": False, "message": "No residuals yet: run the daily ingest + normality."}
    days = days[-lookback_days:]
    df = platform.market_store.read(DATASET, days[0], days[-1])
    mine = df[df["symbol"] == symbol].sort_values("date")
    if mine.empty:
        return {"symbol": symbol, "found": False, "message": f"{symbol} has no residuals in the last "
                                                               f"{len(days)} stored days."}
    last = mine.iloc[-1]
    today = df[df["date"] == last["date"]]
    group = int(last["peer_group"])
    peers = [] if group < 0 else sorted(s for s in today[today["peer_group"] == group]["symbol"] if s != symbol)

    def series(f):
        return {"value": mine[f].tolist(), "mu": mine[f + "_mu"].tolist(), "scale": mine[f + "_scale"].tolist()}

    clean = lambda v: None if v is None or (isinstance(v, float) and np.isnan(v)) else float(v)
    return {
        "symbol": symbol, "found": True, "days": [d.isoformat() for d in mine["date"]],
        "close": mine["close"].tolist(),
        "series": {f: series(f) for f in ("log_return", "log_volume", "delivery_pct")},
        "peer_group": group, "peers": peers[:30], "peer_count": len(peers),
        "latest": {"day": last["date"].isoformat(), "regime": last["regime"], "calendar_key": last["calendar_key"],
                   "residuals": [{"feature": LABELS.get(f, f), "value": clean(last[f]), "baseline": clean(last[f + "_mu"]),
                                  "scale": clean(last[f + "_scale"]), "z": clean(last[f + "_z"]),
                                  "peer_z": clean(last[f + "_pz"])} for f in FEATURES]},
    }
