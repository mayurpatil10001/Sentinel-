"""
Near-misses (build-prompt Phase 6), shared by every detector: a check whose key value reached >= 70 % of its
firing threshold but did not fire ("<=" thresholds such as pinning distance: value within threshold / 0.7).
Recorded only while a capture is active — the live scan, the derivative scan step and the real-day EOD
detectors open one; benchmark injections never do — and never an alert. Detection results are unchanged.
"""
from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import Dict, List, Optional

FRACTION = 0.7
_buffer = contextvars.ContextVar("near_misses", default=None)


@contextmanager
def capture():
    buf: List[Dict] = []
    tok = _buffer.set(buf)
    try:
        yield buf
    finally:
        _buffer.reset(tok)


def active() -> bool:
    return _buffer.get() is not None


def record(pattern: str, threshold: str, value, thr, event_date, evidence: Optional[Dict] = None,
           symbol: Optional[str] = None, segment: Optional[str] = None, sense: str = ">=") -> None:
    """Append a near-miss if a capture is active and value is within the 70 % band of thr (not past it)."""
    buf = _buffer.get()
    if buf is None or value is None or thr is None or value != value or not thr:
        return
    if float(value) * float(thr) <= 0:          # wrong side of a threshold (e.g. volume z -2.3 vs +3): not near
        return
    v, t = abs(float(value)), abs(float(thr))
    near = (FRACTION * t <= v < t) if sense == ">=" else (t < v <= t / FRACTION)
    if near:
        buf.append({"pattern_type": pattern, "threshold_name": threshold, "value": float(value),
                    "threshold_value": float(thr), "event_date": event_date, "evidence": evidence or {},
                    "symbol": symbol, "segment": segment})
