"""
Pump lifecycle state machine (architecture L2 #3), for illiquid / small-cap
instruments:

    dormant → accumulation → markup → distribution → collapse → dormant

Driven by L1 peer residuals (return, log volume, delivery %) and circuit
hits. The alert fires on ENTERING markup (early), naming the state and how
long the previous one lasted. The per-instrument state is kept across days
in the knowledge base (ModelStore, JSON) by the service layer.

Transitions (all thresholds in the registry):
  dormant → accumulation   volume z ≥ accum_z on ≥ accum_days of the last 5 days,
                           delivery z ≥ 0 on those days, |return z| < 2 (quiet price)
  accumulation → markup    Σ return z (last 5) ≥ markup_sum or ≥ 2 upper circuits in 5,
                           and volume z ≥ markup_volume_z          → ALERT
  markup → distribution    volume z ≥ markup_volume_z and delivery z ≤ distribution_z
  markup/distribution → collapse   return z ≤ collapse_z or a lower circuit
  collapse → dormant       5 days with volume z < 1
  any non-dormant state with no progress for timeout_days → dormant
"""
from __future__ import annotations

from datetime import date

from app.detection import near_miss
from app.detection import threshold_registry as reg
from app.detection.public_common import PUBLIC_DATA_NOTE, PublicSignal, clamp01, finite, is_upper_circuit, severity
from app.nirikshak_ai.normality.cusum import H_DECISION

NAME = "pump_lifecycle"
STATES = ("dormant", "accumulation", "markup", "distribution", "collapse")


def new_state() -> dict:
    return {"state": "dormant", "since": None, "days_in_state": 0, "recent": []}


def _z(r, k):
    v = r.get(k)
    return v if finite(v) else 0.0


def step(symbol: str, st: dict, obs: dict, median_turnover_cr: float):
    """
    Advance one instrument by one day. `obs`: day, log_return_pz, log_volume_pz, delivery_pct_pz,
    ret_pct, close, high, low. Returns (new_state_dict, PublicSignal or None). Pure: `st` isn't modified.
    """
    st = {**st, "recent": (st.get("recent", []) + [{
        "day": obs["day"].isoformat(), "rz": _z(obs, "log_return_pz"), "vz": _z(obs, "log_volume_pz"),
        "dz": _z(obs, "delivery_pct_pz"),
        "cv": _z(obs, "cusum_volume_up"), "cr": _z(obs, "cusum_return_up"),
        "uc": is_upper_circuit(obs.get("ret_pct"), obs.get("close"), obs.get("high"), obs.get("band_pct")),
        "lc": bool(finite(obs.get("ret_pct"), obs.get("close"), obs.get("low")) and obs["ret_pct"] < 0
                   and obs["close"] <= obs["low"] * (1 + 1e-6)
                   and is_upper_circuit(-obs["ret_pct"], 1.0, 1.0, obs.get("band_pct"))),
    }])[-5:]}
    if median_turnover_cr >= reg.get("pump_illiquid_turnover_cr"):
        return {**new_state(), "recent": st["recent"]}, None   # not an illiquid instrument: not tracked

    rec, today = st["recent"], st["recent"][-1]
    state, days = st["state"], st.get("days_in_state", 0) + 1
    accum_z, vz_mark = reg.get("pump_accum_volume_z"), reg.get("pump_markup_volume_z")
    nxt = state
    if state == "dormant":
        quiet = [r for r in rec if r["vz"] >= accum_z and r["dz"] >= 0 and abs(r["rz"]) < 2]
        # CUSUM evidence: a persistent volume rise (fired) while the price is still quiet
        persistent = today.get("cv", 0.0) >= H_DECISION and today.get("cr", 0.0) < H_DECISION and abs(today["rz"]) < 2
        if len(quiet) >= reg.get("pump_accum_days") or persistent:
            nxt = "accumulation"
    elif state == "accumulation":
        seg = obs.get("segment")
        markup_thr = reg.get("pump_markup_return_z_sum", seg)
        rz_sum = sum(r["rz"] for r in rec)
        if (rz_sum >= markup_thr
                or sum(r["uc"] for r in rec) >= 2 or today.get("cr", 0.0) >= H_DECISION) and today["vz"] >= vz_mark:
            nxt = "markup"
        elif today["vz"] >= vz_mark:          # volume is there; the price run-up is just short
            near_miss.record(NAME, "pump_markup_return_z_sum", rz_sum, markup_thr, obs["day"],
                             {"return_z_sum_5d": rz_sum, "volume_z": today["vz"]}, symbol=symbol, segment=seg)
    elif state == "markup":
        if today["rz"] <= reg.get("pump_collapse_return_z") or today["lc"]:
            nxt = "collapse"
        elif today["vz"] >= vz_mark and today["dz"] <= reg.get("pump_distribution_delivery_z"):
            nxt = "distribution"
    elif state == "distribution":
        if today["rz"] <= reg.get("pump_collapse_return_z") or today["lc"]:
            nxt = "collapse"
    elif state == "collapse":
        if len(rec) >= 5 and all(r["vz"] < 1 for r in rec):
            nxt = "dormant"
    if nxt == state and state != "dormant" and days > reg.get("pump_timeout_days"):
        nxt = "dormant"

    signal = None
    if nxt == "markup" and state != "markup":
        rz_sum = sum(r["rz"] for r in rec)
        ucs = sum(r["uc"] for r in rec)
        score = clamp01(0.5 + 0.05 * max(0.0, rz_sum - reg.get("pump_markup_return_z_sum", obs.get("segment")))
                        + 0.1 * ucs)
        expl = (f"{symbol}: pump lifecycle entered MARKUP on {today['day']} after {days} day(s) of accumulation "
                f"(rising volume with delivery, quiet price). Last 5 days: return {rz_sum:+.1f}σ vs peers in "
                f"total, {ucs} upper circuit(s), volume {today['vz']:.1f}σ above usual; persistence (CUSUM) "
                f"volume {today.get('cv', 0.0):.1f}, return {today.get('cr', 0.0):.1f} (fires at {H_DECISION:g}). "
                f"Median turnover "
                f"₹{median_turnover_cr:.2f} cr/day. Raised early, before any distribution. {PUBLIC_DATA_NOTE}")
        signal = PublicSignal(NAME, symbol, date.fromisoformat(today["day"]), score, severity(score), expl,
                              {"state": "markup", "previous_state": state, "previous_state_days": days,
                               "return_z_sum_5d": rz_sum, "upper_circuits_5d": ucs,
                               "cusum_volume_up": today.get("cv", 0.0), "cusum_return_up": today.get("cr", 0.0)})
    if nxt != state:
        return {"state": nxt, "since": today["day"], "days_in_state": 1, "recent": rec}, signal
    return {"state": state, "since": st.get("since"), "days_in_state": days, "recent": rec}, signal


def describe(symbol: str, st: dict) -> str:
    """Plain-English current state, e.g. for an alert or the explorer."""
    if st["state"] == "dormant":
        return f"{symbol}: dormant (no pump pattern in progress)."
    return f"{symbol}: {st['state']} for {st['days_in_state']} day(s), since {st['since']}."
