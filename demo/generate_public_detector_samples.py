"""
Generate demo/sample_data/<detector>_{normal,trigger}.json for the public-data
(T1) detectors of architecture Phase D. SYNTHETIC sample data, fixed seed.

    python demo/generate_public_detector_samples.py
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np

OUT = Path(__file__).resolve().parent / "sample_data"
SEED = 20261128


def trading_days(start: date, n: int) -> list:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def meta(detector, scenario, call):
    return {"sample_data": True, "synthetic": True, "detector": detector, "scenario": scenario, "seed": SEED,
            "call": call}


def vdd(rng, trigger):
    d = date(2026, 3, 16)
    rows = [{"symbol": f"SYM{i:02d}", "day": d.isoformat(), "log_volume_pz": round(float(rng.normal(0, 1)), 3),
             "delivery_pct_pz": round(float(rng.normal(0, 1)), 3), "delivery_pct": round(float(rng.normal(45, 6)), 2),
             "delivery_pct_mu": 45.0, "volume": int(rng.integers(50_000, 500_000))} for i in range(30)]
    for r in rows:   # keep the normal day clearly normal
        r["log_volume_pz"] = float(np.clip(r["log_volume_pz"], -2.5, 2.5))
    if trigger:
        rows.append({"symbol": "WASHCO", "day": d.isoformat(), "log_volume_pz": 4.6, "delivery_pct_pz": -3.3,
                     "delivery_pct": 9.5, "delivery_pct_mu": 48.0, "volume": 4_800_000})
    return {"meta": meta("volume_delivery_divergence", "trigger" if trigger else "normal",
                         "detect_volume_delivery_divergence(rows)"), "input": {"rows": rows}}


def bulk(rng, trigger):
    days = trading_days(date(2026, 3, 2), 8)
    deals = []
    for i, d in enumerate(days):   # buyers only buy, sellers only sell → no round trip
        deals.append({"day": d.isoformat(), "symbol": "MIDCAP", "client_name": f"BUYER FUND {i % 3} LTD",
                      "side": "BUY", "quantity": int(rng.integers(100_000, 400_000)), "price": 120.0 + i})
        deals.append({"day": d.isoformat(), "symbol": "MIDCAP", "client_name": f"SELLER CAPITAL {i % 2} LLP",
                      "side": "SELL", "quantity": int(rng.integers(100_000, 400_000)), "price": 120.5 + i})
    if trigger:
        deals.append({"day": days[4].isoformat(), "symbol": "MIDCAP", "client_name": "ALPHA TRADING LLP",
                      "side": "BUY", "quantity": 500_000, "price": 124.0})
        deals.append({"day": days[6].isoformat(), "symbol": "MIDCAP", "client_name": "Alpha Trading L.L.P.",
                      "side": "SELL", "quantity": 480_000, "price": 126.1})
    return {"meta": meta("bulk_deal_roundtrip", "trigger" if trigger else "normal",
                         "detect_bulk_deal_roundtrips(deals, as_of)"),
            "input": {"deals": deals, "as_of": days[6].isoformat()}}


def pump(rng, trigger):
    days = trading_days(date(2026, 1, 5), 40)
    close, hist = 20.0, []
    for i, d in enumerate(days):
        rz, vz, dz, ret = (float(np.clip(rng.normal(0, 0.8), -1.8, 1.8)), float(np.clip(rng.normal(0, 0.7), -1.4, 1.4)),
                           float(rng.normal(0, 0.8)), float(rng.normal(0, 1.2)))
        if trigger and 20 <= i < 28:          # accumulation: volume with delivery, quiet price
            rz, vz, dz, ret = 0.3, 2.1, 0.6, 0.4
        if trigger and 28 <= i < 31:          # markup: upper circuits
            rz, vz, dz, ret = 2.6, 3.2, 0.2, 5.0
        prev = close
        close = round(prev * (1 + ret / 100), 2)
        high = close if (trigger and 28 <= i < 31) else round(close * 1.01, 2)
        hist.append({"day": d.isoformat(), "log_return_pz": rz, "log_volume_pz": vz, "delivery_pct_pz": dz,
                     "ret_pct": round((close / prev - 1) * 100, 3), "close": close, "high": high,
                     "low": round(close * 0.985, 2)})
    return {"meta": meta("pump_lifecycle", "trigger" if trigger else "normal",
                         "for obs in history: state, signal = step(symbol, state, obs, median_turnover_cr)"),
            "input": {"symbol": "TINYPUMP", "median_turnover_cr": 0.8, "history": hist}}


def circuit(rng, trigger):
    days = trading_days(date(2026, 2, 2), 10)
    close, hist = 15.0, []
    for i, d in enumerate(days):
        ret = float(np.clip(rng.normal(0.2, 1.5), -3, 3))
        hit = trigger and i in (3, 5, 6, 8)
        if hit:
            ret = 5.0
        prev = close
        close = round(prev * (1 + ret / 100), 2)
        hist.append({"day": d.isoformat(), "ret_pct": round((close / prev - 1) * 100, 3), "close": close,
                     "high": close if hit else round(close * 1.012, 2)})
    return {"meta": meta("circuit_streak", "trigger" if trigger else "normal",
                         "detect_circuit_streak(symbol, history, median_turnover_cr, peer_upper_circuit_rate)"),
            "input": {"symbol": "CIRCUITCO", "median_turnover_cr": 1.5, "peer_upper_circuit_rate": 0.02,
                      "history": hist}}


def preann(rng, trigger):
    days = trading_days(date(2025, 6, 2), 140)
    mkt = rng.normal(0.0004, 0.009, len(days))
    stock = 0.0002 + 1.1 * mkt + rng.normal(0, 0.012, len(days))
    vz = np.clip(rng.normal(0, 1, len(days)), -2, 2)
    ann_i = 134
    if trigger:
        stock[ann_i - 5:ann_i] += 0.025       # +2.5 %/day abnormal in the 5 days before the results
        vz[ann_i - 5:ann_i] = 2.8
    return {"meta": meta("pre_announcement", "trigger" if trigger else "normal",
                         "detect_pre_announcement(symbol, stock_ret, market_ret, volume_z, announcements)"),
            "input": {"symbol": "INSIDERCO", "days": [d.isoformat() for d in days],
                      "stock_ret": [round(float(x), 6) for x in stock], "market_ret": [round(float(x), 6) for x in mkt],
                      "volume_z": [round(float(x), 3) for x in vz],
                      "announcements": [{"day": days[ann_i].isoformat(), "category": "Financial Result Updates"}]}}


def main():
    OUT.mkdir(exist_ok=True)
    for name, fn in (("volume_delivery_divergence", vdd), ("bulk_deal_roundtrip", bulk), ("pump_lifecycle", pump),
                     ("circuit_streak", circuit), ("pre_announcement", preann)):
        for trigger in (False, True):
            data = fn(np.random.default_rng(SEED), trigger)
            (OUT / f"{name}_{'trigger' if trigger else 'normal'}.json").write_text(
                json.dumps(data, indent=1), encoding="utf-8")
    print("wrote", OUT)


if __name__ == "__main__":
    main()
