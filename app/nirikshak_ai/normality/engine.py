"""
The L1 normality engine: one call per trading day.

    result = engine.step(day_data)

Order inside a step (score BEFORE learning, so today's anomaly isn't
absorbed into "normal" first):
  1. features, z vs each instrument's own baseline (yesterday's state)
  2. calendar adjustment
  3. residual vs peer group, market regime label
  4. learn: baselines (quarantine-weighted by the peer residual), calendar
     offsets, peer return history / clustering, regime model
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import numpy as np

from app.nirikshak_ai.normality.quarantine import SCALE_BIAS, Quarantine
from app.nirikshak_ai.normality.baselines import RobustBaselines
from app.nirikshak_ai.normality.cusum import Cusum
from app.nirikshak_ai.normality.features import FEATURES, DayData, derive
from app.nirikshak_ai.normality.peers import PeerGroups
from app.nirikshak_ai.normality.regime import RegimeModel, market_features
from app.nirikshak_ai.normality.seasonality import Seasonality

STATE_VERSION = 5   # 5: CUSUM persistence state (4: cross-sectional scale floor)


@dataclass
class DayResult:
    day: date
    symbols: list
    values: np.ndarray       # (N, F) today's features
    baseline: np.ndarray     # (N, F) baseline location used for scoring
    scale: np.ndarray        # (N, F) baseline scale
    z: np.ndarray            # (N, F) vs own baseline, calendar-adjusted
    peer_z: np.ndarray       # (N, F) z minus the peer group's median z
    peer_group: np.ndarray   # (N,) -1 = whole market
    regime: str
    calendar_key: str
    n_obs: np.ndarray = None # (N, F) baseline observations BEFORE today (warm-up per feature, L3 masking)
    cusum: np.ndarray = None # (N, 3) one-sided CUSUM after today (normality/cusum.py), NaN = residual missing
    cusum_n: np.ndarray = None  # (N, 3) residuals the CUSUM had seen before today


class NormalityEngine:
    def __init__(self, quarantine_enabled: bool = True, calendar: Optional[dict] = None, alpha: float = 0.05,
                 min_obs: int = 10, peer_k: int = 20, seed: int = 7):
        self.quarantine_enabled = quarantine_enabled
        self.baselines = RobustBaselines(alpha=alpha, min_obs=min_obs,
                                         scale_bias=SCALE_BIAS if quarantine_enabled else 1.0)
        self.quarantine = Quarantine(quarantine_enabled)
        self.seasonality = Seasonality(calendar)
        self.peers = PeerGroups(k=peer_k, seed=seed)
        self.regime = RegimeModel()
        self.cusum = Cusum()
        self.last_close: dict[str, float] = {}
        self.last_day: Optional[date] = None

    def step(self, dd: DayData) -> DayResult:
        if self.last_day is not None and dd.day <= self.last_day:
            raise ValueError(f"Days must be fed in order: got {dd.day} after {self.last_day}.")
        prev = np.array([self.last_close.get(s, np.nan) for s in dd.symbols])
        X = derive(dd, prev)
        idx = self.baselines.ensure(dd.symbols)
        pidx = self.peers.ensure(dd.symbols, dd.sector)

        n_obs = self.baselines.n[idx].copy()
        z_raw, mu, scale = self.baselines.score(idx, X)
        key = self.seasonality.key(dd.day)
        z = self.seasonality.adjust(key, z_raw)
        pz = self.peers.residuals(pidx, z)
        groups = self.peers.group[pidx].copy()
        cus, cus_n = self.cusum.update(dd.symbols, pz)          # persistence evidence (a statistic, not learned)
        mkt = market_features(X[:, FEATURES.index("log_return")], dd.turnover)
        regime = self.regime.label(mkt)

        self.baselines.update(idx, X, self.quarantine.weights(idx, pz))
        self.seasonality.update(key, z_raw)
        self.peers.update(pidx, X[:, FEATURES.index("log_return")])
        self.regime.update(mkt)
        for s, c in zip(dd.symbols, dd.close):
            if c > 0:
                self.last_close[s] = float(c)
        self.last_day = dd.day
        return DayResult(dd.day, list(dd.symbols), X, mu, scale, z, pz, groups, regime, key, n_obs, cus, cus_n)

    def state_dict(self) -> dict:
        return {"version": STATE_VERSION, "features": list(FEATURES), "quarantine": self.quarantine_enabled,
                "last_day": self.last_day.isoformat() if self.last_day else None,
                "last_close": dict(sorted(self.last_close.items())),
                "baselines": self.baselines.state_dict(), "seasonality": self.seasonality.state_dict(),
                "peers": self.peers.state_dict(), "regime": self.regime.state_dict(),
                "cusum": self.cusum.state_dict(),
                "quarantine_state": self.quarantine.state_dict()}

    def load_state_dict(self, st: dict) -> None:
        if st.get("version") != STATE_VERSION or st.get("features") != list(FEATURES):
            raise ValueError("Normality state was written by a different version / feature set.")
        self.quarantine_enabled = st["quarantine"]
        self.last_day = date.fromisoformat(st["last_day"]) if st["last_day"] else None
        self.last_close = dict(st["last_close"])
        self.baselines.load_state_dict(st["baselines"])
        self.seasonality.load_state_dict(st["seasonality"])
        self.peers.load_state_dict(st["peers"])
        self.regime.load_state_dict(st["regime"])
        self.cusum.load_state_dict(st["cusum"])
        self.quarantine.load_state_dict(st["quarantine_state"])
