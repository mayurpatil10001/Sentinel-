"""
Calendar adjustment. Each day gets one calendar key (config-driven, first
match wins): expiry_day, pre_holiday, rebalance, results_season, weekday_N.
For each key the layer learns the typical market-wide z (cross-sectional
median) and subtracts it, so "every stock trades more on expiry day" doesn't
look anomalous.
"""
from __future__ import annotations

import warnings
from datetime import date, timedelta

import numpy as np

from app.nirikshak_ai.normality.features import FEATURES


class Seasonality:
    def __init__(self, config: dict | None = None, alpha: float = 0.1):
        cfg = config or {}
        self.alpha = alpha
        # [{"from": "YYYY-MM-DD", "weekday": 0..4}] — monthly expiry = last such weekday of the month
        self.expiry_rules = sorted(cfg.get("expiry_weekday", [{"from": "2000-01-01", "weekday": 3}]),
                                   key=lambda r: str(r["from"]))
        self.holidays = {date.fromisoformat(str(d)) for d in cfg.get("holidays", [])}
        self.rebalance = {date.fromisoformat(str(d)) for d in cfg.get("rebalance_days", [])}
        self.results_months = set(cfg.get("results_months", []))
        self.offsets: dict[str, list] = {}

    def _trading(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def _expiry_weekday(self, d: date) -> int:
        wd = self.expiry_rules[0]["weekday"]
        for r in self.expiry_rules:
            if d >= date.fromisoformat(str(r["from"])):
                wd = r["weekday"]
        return wd

    def is_expiry_day(self, d: date) -> bool:
        wd = self._expiry_weekday(d)
        last = (date(d.year + d.month // 12, d.month % 12 + 1, 1)) - timedelta(days=1)
        while last.weekday() != wd:
            last -= timedelta(days=1)
        while not self._trading(last):          # holiday on expiry → previous trading day
            last -= timedelta(days=1)
        return d == last

    def key(self, d: date) -> str:
        nxt = d + timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += timedelta(days=1)
        if self.is_expiry_day(d):
            return "expiry_day"
        if nxt in self.holidays:
            return "pre_holiday"
        if d in self.rebalance:
            return "rebalance"
        if d.month in self.results_months:
            return "results_season"
        return f"weekday_{d.weekday()}"

    def adjust(self, key: str, z: np.ndarray) -> np.ndarray:
        off = np.array(self.offsets.get(key, [0.0] * len(FEATURES)))
        return z - off

    def update(self, key: str, z_raw: np.ndarray) -> None:
        if z_raw.size == 0 or np.all(np.isnan(z_raw)):
            return
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)   # all-NaN columns → NaN, handled below
            med = np.nanmedian(z_raw, axis=0)
        off = np.array(self.offsets.get(key, [0.0] * len(FEATURES)))
        self.offsets[key] = np.where(np.isnan(med), off, off + self.alpha * (med - off)).tolist()

    def state_dict(self) -> dict:
        return {"alpha": self.alpha, "offsets": self.offsets}

    def load_state_dict(self, st: dict) -> None:
        self.alpha = st["alpha"]
        self.offsets = {k: list(v) for k, v in st["offsets"].items()}
