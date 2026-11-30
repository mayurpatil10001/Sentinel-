"""
Shadow mode for learned (L1) baselines in live scans — owner decision 2026-11-28:
run them alongside the live fixed-threshold check WITHOUT acting on them, and
log how their decisions differ. The default is not switched.

    <data_dir>/shadow/basis_l1.jsonl   one line per live basis check:
        {at, symbol, fixed_threshold, l1_threshold, fixed_fired, l1_fired, deviation, l1_scale_day}

Every entry point swallows its own errors: shadow mode can never change or
break a live scan.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)
_lock = threading.Lock()


def _file(platform) -> Path:
    return Path(platform.ai_dir or platform.data_dir) / "shadow" / "basis_l1.jsonl"


def _l1_basis_scale(platform, symbol: str):
    ms = platform.market_store
    days = ms.dates("residuals")
    if not days:
        return None, None
    df = ms.read("residuals", days[-1], days[-1], columns=["symbol", "basis_scale"])
    row = df[df["symbol"] == symbol]
    return (float(row["basis_scale"].iloc[0]) if len(row) else None), days[-1].isoformat()


def record_basis_shadow(symbol, spot_price, futures_price, expiry_date, snapshot_time, fixed_signal,
                        platform=None) -> None:
    try:
        from app.detection.basis_distortion import (BASIS_DEVIATION_THRESHOLD, detect_basis_distortion,
                                                    l1_basis_threshold)
        if platform is None:
            from app.platform.profile import get_platform
            platform = get_platform()
        scale, scale_day = _l1_basis_scale(platform, symbol)
        thr = l1_basis_threshold(scale)
        shadow = detect_basis_distortion(symbol=symbol, exchange="NSE", spot_price=spot_price,
                                         futures_price=futures_price, expiry_date=expiry_date,
                                         snapshot_time=snapshot_time, basis_deviation_threshold=thr)
        rec = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "symbol": symbol,
               "fixed_threshold": BASIS_DEVIATION_THRESHOLD, "l1_threshold": thr,
               "l1_available": scale is not None, "l1_scale_day": scale_day,
               "fixed_fired": fixed_signal is not None, "l1_fired": shadow is not None}
        p = _file(platform)
        p.parent.mkdir(parents=True, exist_ok=True)
        with _lock, open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception as e:  # never affects the live scan
        logger.warning("[shadow] basis L1 shadow check failed for %s: %s", symbol, e)


def summary(platform) -> dict:
    p = _file(platform)
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []
    both = sum(r["fixed_fired"] and r["l1_fired"] for r in rows)
    only_fixed = sum(r["fixed_fired"] and not r["l1_fired"] for r in rows)
    only_l1 = sum(r["l1_fired"] and not r["fixed_fired"] for r in rows)
    return {"checks": len(rows), "with_l1_baseline": sum(r["l1_available"] for r in rows), "both_fired": both,
            "only_fixed_fired": only_fixed, "only_l1_fired": only_l1,
            "agreement": (1 - (only_fixed + only_l1) / len(rows)) if rows else None,
            "note": "Shadow only: live alerts use the fixed threshold; the L1 version is logged, never acted on."}
