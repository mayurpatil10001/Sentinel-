"""
L3 anomaly scores per instrument per day from the L1 residuals table.

    anomaly       MarketStore dataset per day: symbol, hst, hst_z, maha_z,
                  anomaly_score, attr_<feature> for every feature, top_features
    l3_anomaly    ModelStore entry, JSON state (one version per run)
"""
from __future__ import annotations

import logging
import time
from datetime import date

import numpy as np
import pandas as pd

from app.nirikshak_ai.anomaly import AnomalyEngine
from app.nirikshak_ai.normality import FEATURES

logger = logging.getLogger(__name__)
MODEL_NAME = "l3_anomaly"
DATASET = "anomaly"


def load_engine(model_store) -> AnomalyEngine:
    eng = AnomalyEngine()
    st = model_store.load(MODEL_NAME)
    if st is not None:
        eng.load_state_dict(st)
    return eng


def anomaly_frame(res) -> pd.DataFrame:
    out = {"symbol": res.symbols, "hst": res.hst, "hst_z": res.hst_z, "maha_z": res.maha_z,
           "anomaly_score": res.anomaly_score, "anomaly_z": res.anomaly_z}
    from app.nirikshak_ai.anomaly.inputs import L3_FEATURES
    for j, f in enumerate(L3_FEATURES):
        out["attr_" + f] = res.attribution[:, j]
    out["top_features"] = [", ".join(L3_FEATURES[k] for k in np.argsort(-row)[:3] if row[k] > 0)
                           for row in res.attribution]
    out["score_source"] = res.winner or [""] * len(res.symbols)
    out["driver"] = res.driver or [""] * len(res.symbols)
    return pd.DataFrame(out)


def step_day(engine, residuals: pd.DataFrame, day: date):
    from app.nirikshak_ai.anomaly.inputs import prepare
    from app.services.normality_service import l3_inputs
    raw, n = l3_inputs(residuals)
    x, _caps = prepare(residuals["symbol"].tolist(), raw, n)
    return engine.step(day, residuals["symbol"].tolist(), x, residuals["peer_group"].to_numpy())


def run_anomaly(platform, start: date, end: date) -> dict:
    t0 = time.monotonic()
    eng = load_engine(platform.model_store)
    days = [d for d in platform.market_store.dates("residuals")
            if start <= d <= end and (eng.last_day is None or d > eng.last_day)]
    for d in days:
        res = step_day(eng, platform.market_store.read("residuals", d, d), d)
        platform.market_store.write(DATASET, d, anomaly_frame(res))
    version = platform.model_store.save(MODEL_NAME, eng.state_dict(), meta={"days": len(days)}) if days else None
    secs = round(time.monotonic() - t0, 2)
    logger.info("L3 anomaly: %d day(s) scored in %.2fs (state version %s)", len(days), secs, version)
    return {"days_scored": len(days), "state_version": version, "seconds": secs,
            "last_day": eng.last_day.isoformat() if eng.last_day else None}
