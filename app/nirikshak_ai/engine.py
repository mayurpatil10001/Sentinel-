"""
NirikshakEngine: verdict learning state (build-prompt Phase 5). Pure NumPy, one instance per process, a lock.

It learns ONLY from records the service builds from the verdict log (analyst / SEBI) and, separately, from
public weak labels (exchange surveillance lists, price-band cuts) in a weak-label head that never counts
toward activation. The service owns the DB: the verdict log, KB events, rebuild and the alert AI columns.

learn(rec) order: prequential predict -> record metric -> update learners / ensemble / calibration -> case
memory -> drift detectors. Inputs are standardised with running stats of the learned features (test-then-
train: the stats see a case only after it was predicted) and clipped to +-10.

rec: {verdict_id, alert_id, label, weight, reviewer, pattern_type, features (schema-current list), is_demo}
"""
from __future__ import annotations

import threading
from collections import defaultdict

import numpy as np

from app.nirikshak_ai.case_memory import CaseMemory
from app.nirikshak_ai.drift import Adwin, PageHinkley
from app.nirikshak_ai.explain import explain
from app.nirikshak_ai import fusion as fu
from app.nirikshak_ai.feature_library import CATALOGUE, FeatureSelector
from app.nirikshak_ai.learners.base import log_loss
from app.nirikshak_ai.models import GLOBAL, PatternModels
from app.nirikshak_ai.schema import FEATURE_NAMES, SCHEMA_VERSION

TRAINABLE = {"confirmed_manipulation": 1, "false_positive": 0}
DRIFT_BOOST_UPDATES = 100
Z_CAP = 10.0


class ReviewerCap:
    """
    Per-reviewer influence cap, applied when a verdict is learned: within a pattern no reviewer may hold more
    than `cap` of the training weight so far; an over-share reviewer's new verdicts are scaled down.
    shortcut: earlier samples are not re-weighted retroactively (online learners can't); a full rebuild
    replays in the same order, so the result is still deterministic.
    """

    def __init__(self, cap: float):
        self.cap = cap
        self.totals: dict = defaultdict(lambda: defaultdict(float))

    def weight(self, pattern: str, reviewer: str, w: float) -> float:
        t = self.totals[pattern]
        t[reviewer] += w
        total = sum(t.values())
        wr, others = t[reviewer], total - t[reviewer]
        if wr / total > self.cap and others > 0:
            f = self.cap * others / ((1 - self.cap) * wr)
            t[reviewer] -= w * (1 - f)
            return w * f
        return w

    def state_dict(self) -> dict:
        return {"cap": self.cap, "totals": {p: dict(r) for p, r in self.totals.items()}}

    def load_state_dict(self, d: dict) -> None:
        self.cap = d["cap"]
        self.totals = defaultdict(lambda: defaultdict(float))
        for p, r in d["totals"].items():
            self.totals[p].update(r)


class NirikshakEngine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        cs = cfg["cold_start"]
        self.names = FEATURE_NAMES
        d = len(self.names)
        self.models = PatternModels(d, cs["min_verdicts"], cs["min_per_class"])
        self.weak = PatternModels(d, cs["min_verdicts"], cs["min_per_class"])
        self.memory = CaseMemory(d)
        fc = cfg.get("fusion", {})
        self.fusion = fu.FusionLearner(k=int(fc.get("k", 20)), min_verdicts=cs["min_verdicts"],
                                       min_per_class=cs["min_per_class"], step=float(fc.get("step", 0.05)))
        self._ix = {n: i for i, n in enumerate(self.names)}
        self.features = FeatureSelector(cfg.get("feature_library", {}))
        self._lib_ix = np.array([self._ix[f] for f in CATALOGUE])
        self.cap = ReviewerCap(cfg["reviewer_cap"])
        self.drift: dict = {}
        self.n_demo, self.n_learned, self.n_weak = 0, 0, 0
        self.kb_version = 0
        self.frozen = False          # set by the service from freeze / unfreeze KB events
        self.frozen_thresholds = False
        self.ll_hist: list = []      # [kb version of the learned verdict, global rolling log-loss over last 50]
        self.lock = threading.RLock()

    # -- helpers ------------------------------------------------------------------------------------------
    def _std(self, x) -> np.ndarray:
        x = np.asarray(x, dtype=float)
        return np.clip((x - self.memory.mean) / self.memory._std(), -Z_CAP, Z_CAP)

    def _mask(self, x: np.ndarray) -> np.ndarray:
        """Catalogue features reach the learners only while active (inactive = missing, so they add nothing)."""
        m = x.copy()
        off = [i for f, i in zip(CATALOGUE, self._lib_ix) if f not in self.features.active]
        m[off] = np.nan
        return m

    def _components(self, x: np.ndarray, xs: np.ndarray, pattern: str) -> dict:
        """Fusion inputs for one alert: its frozen features (unmasked) and the heads' current estimates."""
        g = lambda n: None if np.isnan(x[self._ix[n]]) else float(x[self._ix[n]])
        from app.nirikshak_ai.normality.cusum import NAMES as CUSUM
        return fu.components(detector=g("rule_score"), anomaly=g("l3_anomaly_score"),
                             verdict_head=self.models.predict(xs, pattern)["probability"],
                             weak_head=self.weak.predict(xs, pattern)["probability"],
                             cusum={c: g(f"l1_{c}") for c in CUSUM},
                             network_proximity=g("lib_network_proximity"), fingerprint_match=g("lib_fingerprint_match"),
                             forecast_prior=g("lib_forecast_risk_30d"))

    def priority(self, features, pattern: str) -> dict:
        """case_priority with its per-component breakdown (cheap: no similar-case search)."""
        with self.lock:
            raw = np.array([np.nan if v is None else float(v) for v in features], dtype=float)
            comp = self._components(raw, self._std(self._mask(raw)), pattern)
            p, br = fu.priority(comp, self.fusion.weights)
            return {"case_priority": round(p, 4), "breakdown": br, "components": comp,
                    "fusion_learned": self.fusion.active()}

    def _drift(self, pattern: str) -> dict:
        if pattern not in self.drift:
            self.drift[pattern] = {"ph": PageHinkley(), "adwin": Adwin(), "boost_left": 0, "events": 0,
                                   "last": None}
        return self.drift[pattern]

    # -- learning -----------------------------------------------------------------------------------------
    def learn(self, rec: dict, version: int = 0) -> dict:
        with self.lock:
            raw = np.array([np.nan if v is None else float(v) for v in rec["features"]], dtype=float)
            x = self._mask(raw)
            pattern, events = rec["pattern_type"], []
            y = TRAINABLE.get(rec["label"])
            before = self.models.bundles.get(pattern)
            metrics_before = before.metrics.rolling() if before else None
            if y is not None:
                comp = self._components(raw, self._std(x), pattern)    # prequential: before learning this verdict
                w = self.cap.weight(pattern, rec["reviewer"], float(rec["weight"]))
                p = self.models.update(self._std(x), y, w, pattern)["pattern"]
                self.ll_hist.append([int(version), self.models.bundles[GLOBAL].metrics.rolling_log_loss(50)])
                self.n_learned += 1
                self.n_demo += bool(rec.get("is_demo"))
                d = self._drift(pattern)
                if d["boost_left"] > 0:
                    d["boost_left"] -= 1
                    self.models.set_lr_scale(pattern, 1.0 + d["boost_left"] / DRIFT_BOOST_UPDATES)
                kinds = [k for k, hit in (("page_hinkley_log_loss", d["ph"].update(log_loss(p, y))),
                                          ("adwin_positive_rate", d["adwin"].update(float(y)))) if hit]
                if kinds:
                    d["boost_left"], d["events"] = DRIFT_BOOST_UPDATES, d["events"] + 1
                    d["last"] = {"verdict_id": rec["verdict_id"], "detectors": kinds}
                    self.models.set_lr_scale(pattern, 2.0)
                    events.append({"event_type": "drift_detected", "pattern_type": pattern, "detectors": kinds})
                fev = self.fusion.update(comp, y)
                if fev:
                    events.append(fev)
            self.memory.add(raw, rec["label"], rec["alert_id"], pattern)
            if y is not None:
                rows = [(r, TRAINABLE[m["label"]]) for r, m in zip(self.memory.X, self.memory.meta) if m["label"] in TRAINABLE]
                events += self.features.step(rec.get("week", ""), self.names, [r for r, _ in rows], [t for _, t in rows])
            after = self.models.bundles.get(pattern)
            return {"events": events, "metrics_before": metrics_before,
                    "metrics_after": after.metrics.rolling() if after else None, "trained": y is not None}

    def learn_weak(self, rec: dict) -> None:
        """Public weak label (exchange surveillance list / price-band cut) — separate head, no activation."""
        with self.lock:
            x = self._mask(np.array([np.nan if v is None else float(v) for v in rec["features"]], dtype=float))
            self.weak.update(self._std(x), int(rec["y"]), float(rec["weight"]), rec["pattern_type"])
            self.n_weak += 1

    def safety_target(self, window: int = 50, worsen_pct: float = 25.0):
        """Version to roll back to if the global rolling log-loss over the last `window` verdicts is more than
        worsen_pct % worse than `window` updates earlier (needs 2 × window learned verdicts), else None."""
        if len(self.ll_hist) < 2 * window:
            return None
        then_v, then_ll = self.ll_hist[-1 - window]
        now_ll = self.ll_hist[-1][1]
        if then_ll and now_ll > then_ll * (1 + worsen_pct / 100.0):
            return {"to_version": then_v, "log_loss_then": then_ll, "log_loss_now": now_ll}
        return None

    # -- scoring ------------------------------------------------------------------------------------------
    def score(self, features, pattern: str, alert_id=None) -> dict:
        with self.lock:
            x = self._mask(np.array([np.nan if v is None else float(v) for v in features], dtype=float))
            xs = self._std(x)
            pred = self.models.predict(xs, pattern)
            top = []
            if pred["status"] == "active":
                contrib = self.models.bundles[pattern].logistic.contributions(xs)
                for i in np.argsort(-np.abs(contrib), kind="stable")[:5]:
                    if contrib[i] != 0:
                        top.append({"name": self.names[i], "contribution": round(float(contrib[i]), 4),
                                    "value": None if np.isnan(x[i]) else float(x[i])})
            weak = self.weak.predict(xs, pattern)
            d = self.drift.get(pattern)
            a = {**pred, "top_features": top, "kb_version": self.kb_version,
                 "similar_cases": self.memory.similar(x, k=5, pattern_type=pattern, exclude_alert=alert_id),
                 "min_per_class": self.models.min_per_class,
                 "weak_probability": weak["probability"], "trained_on_demo": self.n_demo,
                 "drift": bool(d and d["boost_left"] > 0)}
            a.setdefault("needed", self.models.min_verdicts)
            pr = self.priority(features, pattern)
            a.update(case_priority=pr["case_priority"], priority_breakdown=pr["breakdown"],
                     fusion_learned=pr["fusion_learned"], **{c: pr["components"][c] for c in (*fu.INTEL, fu.FORECAST)})
            a["explanation"] = explain(a)
            return a

    def status(self) -> dict:
        with self.lock:
            per = {}
            for k, b in self.models.bundles.items():
                if k == GLOBAL:
                    continue
                d = self.drift.get(k)
                per[k] = {"verdicts": sum(b.counts), "confirmed": b.counts[1], "false_positive": b.counts[0],
                          "active": self.models.is_active(k), "ensemble_weights": dict(b.ens.weights),
                          "rolling": b.metrics.rolling(), "all_time": b.metrics.all_time(),
                          "calibration_curve": b.metrics.calibration_curve(),
                          "drift": {"events": d["events"], "boost_left": d["boost_left"], "last": d["last"]} if d else None}
            g = self.models.bundles[GLOBAL]
            return {"kb_version": self.kb_version, "patterns": per, "learned": self.n_learned,
                    "learned_demo": self.n_demo, "cases": len(self.memory.X), "weak_labels": self.n_weak,
                    "global": {"verdicts": sum(g.counts), "ensemble_weights": dict(g.ens.weights),
                               "rolling": g.metrics.rolling()},
                    "cold_start": {"min_verdicts": self.models.min_verdicts, "min_per_class": self.models.min_per_class},
                    "feature_library": {"active": list(self.features.active), "catalogue": len(CATALOGUE)},
                    "fusion": {"weights": dict(self.fusion.weights), "learned": self.fusion.active(),
                               "fixed": dict(fu.FIXED), "k": self.fusion.k, "cases": len(self.fusion.records)}}

    # -- state --------------------------------------------------------------------------------------------
    def state_dict(self) -> dict:
        with self.lock:
            return {"models": self.models.state_dict(), "weak": self.weak.state_dict(),
                    "memory": self.memory.state_dict(), "cap": self.cap.state_dict(),
                    "drift": {k: {"ph": v["ph"].state_dict(), "adwin": v["adwin"].state_dict(),
                                  "boost_left": v["boost_left"], "events": v["events"], "last": v["last"]}
                              for k, v in self.drift.items()},
                    "n_demo": self.n_demo, "n_learned": self.n_learned, "n_weak": self.n_weak,
                    "kb_version": self.kb_version, "ll_hist": [list(r) for r in self.ll_hist],
                    "fusion": self.fusion.state_dict(), "features": self.features.state_dict(),
                    "schema_version": SCHEMA_VERSION}

    def load_state_dict(self, st: dict) -> None:
        with self.lock:
            self.models.load_state_dict(st["models"]); self.weak.load_state_dict(st["weak"])
            self.memory.load_state_dict(st["memory"]); self.cap.load_state_dict(st["cap"])
            self.drift = {}
            for k, v in st["drift"].items():
                d = self._drift(k)
                d["ph"].load_state_dict(v["ph"]); d["adwin"].load_state_dict(v["adwin"])
                d.update(boost_left=v["boost_left"], events=v["events"], last=v["last"])
            self.n_demo, self.n_learned, self.n_weak = st["n_demo"], st["n_learned"], st["n_weak"]
            self.kb_version = st["kb_version"]
            self.ll_hist = [list(r) for r in st.get("ll_hist", [])]
            if "fusion" in st:
                self.fusion.load_state_dict(st["fusion"])
            if "features" in st:
                self.features.load_state_dict(st["features"])
