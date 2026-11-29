"""
Volume–delivery divergence (architecture L2 #1): volume far above the
instrument's baseline while delivery % is far below it, both measured
against peers (L1 residuals). Trades that don't end in delivery at high
volume are a public proxy for wash / circular trading.

Input: one day's residual rows (dicts with symbol, day, log_volume_pz,
delivery_pct_pz, delivery_pct, delivery_pct_mu, volume).
"""
from __future__ import annotations

from app.detection import near_miss
from app.detection import threshold_registry as reg
from app.detection.public_common import PUBLIC_DATA_NOTE, PublicSignal, clamp01, finite, severity

NAME = "volume_delivery_divergence"


def detect_volume_delivery_divergence(rows: list[dict]) -> list[PublicSignal]:
    out = []
    for r in rows:
        seg = r.get("segment")                     # adapted thresholds apply per segment (base otherwise)
        vz_min, dz_max = reg.get("vdd_volume_z", seg), reg.get("vdd_delivery_z", seg)
        vz, dz = r.get("log_volume_pz"), r.get("delivery_pct_pz")
        if not finite(vz, dz) or vz < vz_min or dz > dz_max:
            if finite(vz, dz) and dz <= dz_max:     # delivery side met, volume just short
                near_miss.record(NAME, "vdd_volume_z", vz, vz_min, r["day"],
                                 {"log_volume_pz": vz, "delivery_pct_pz": dz}, symbol=r["symbol"], segment=seg)
            continue
        score = clamp01(0.4 + 0.1 * (vz - vz_min) + 0.1 * (dz_max - dz))
        expl = (f"{r['symbol']}: volume {vz:.1f}σ above its usual level versus peers while delivery % "
                f"is {abs(dz):.1f}σ below (today {r.get('delivery_pct', float('nan')):.1f}% vs baseline "
                f"{r.get('delivery_pct_mu', float('nan')):.1f}%). Much of the volume did not end in delivery. "
                f"{PUBLIC_DATA_NOTE}")
        out.append(PublicSignal(NAME, r["symbol"], r["day"], score, severity(score), expl,
                                {"log_volume_pz": vz, "delivery_pct_pz": dz,
                                 "delivery_pct": r.get("delivery_pct"), "volume": r.get("volume")}))
    return out
