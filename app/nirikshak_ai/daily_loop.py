"""
The daily self-adaptation loop (architecture Part 3), laptop profile.

    1 INGEST    steps.ingest(day) → L0 gate result
    2 SCORE     score today with the CHAMPION (yesterday's KB) → Daily Case List
                (score BEFORE learning, so today's anomalies aren't absorbed first)
    3 ADAPT     CHALLENGER = champion + today's L1/L3 updates (quarantined)
    4 EVALUATE  a) synthetic injection benchmark: recall@K
                b) prequential verdict metrics (only once ≥ 30 verdicts and a verdict head exist)
                c) alert-volume stability: today's case count ≤ 3× its 20-day median
                d) normal-day false-alert rate on the 10 most recent quiet days
                plus: challenger state must be finite (a corrupted state is never promoted)
    5 PROMOTE   not worse beyond tolerance on every check → new KB version; else keep champion
    6 REPORT    drift report + Daily Briefing

Ports only: ModelStore (KB versions, events, briefings) and Clock. Data
access is injected as `steps` by the service layer. Never acts externally.
KB entries: kb (promoted states), kb_events, daily_briefing, model_lab.
"""
from __future__ import annotations

import copy
import json
import time
from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional

import numpy as np

from app.nirikshak_ai.anomaly import AnomalyEngine
from app.nirikshak_ai.anomaly.inputs import prepare
from app.nirikshak_ai.benchmark import run_benchmark
from app.nirikshak_ai.normality import FEATURES, NormalityEngine

KB, EVENTS, BRIEFING, LAB = "kb", "kb_events", "daily_briefing", "model_lab"
DEFAULTS = {"analyst_budget": 20, "case_threshold": 3.0, "recall_tolerance": 0.10,
            "false_alert_tolerance": 0.01, "volume_factor": 3.0, "min_verdicts": 30, "quiet_days": 10}


class Brain:
    """L1 + L3 together: one step = score with the current state, then learn."""

    def __init__(self, calendar: Optional[dict] = None):
        self.l1 = NormalityEngine(calendar=calendar)
        self.l3 = AnomalyEngine()

    def step(self, dd):
        r1 = self.l1.step(dd)
        x, caps = prepare(r1.symbols, r1.peer_z, r1.n_obs)     # warm-up mask + ±10 cap, NaN stays NaN
        r3 = self.l3.step(dd.day, r1.symbols, x, r1.peer_group)
        return _Step(r1, r3, caps)

    def state_dict(self) -> dict:
        return {"l1": self.l1.state_dict(), "l3": self.l3.state_dict()}

    def load_state_dict(self, st: dict) -> None:
        self.l1.load_state_dict(st["l1"])
        self.l3.load_state_dict(st["l3"])


@dataclass
class _Step:
    l1: object
    l3: object
    caps: list = None

    @property
    def anomaly_score(self):
        return self.l3.anomaly_score


@dataclass
class Steps:
    ingest: Callable[[date], dict]                   # {"passed": bool, "quality": str, ...}
    day_input: Callable[[date], object]              # DayData or None
    write_scores: Callable[[date, object, object], None]
    signals: Callable[[date], list]                  # public-detector signals (dicts) for the day
    quiet_inputs: Callable[[list], list]             # [(peer_z, groups)] for stored quiet days
    verdict_count: Callable[[], int]


def _state_ok(brain: Brain) -> bool:
    """No non-finite value in the learned L1 baselines, HST masses or Mahalanobis groups."""
    b, m = brain.l1.baselines, brain.l3.maha
    arrays = [b.mu, b.mad, brain.l3.hst.r] + [g["mu"] for g in m.groups.values()] + [g["cov"] for g in m.groups.values()]
    return all(bool(np.all(np.isfinite(a))) for a in arrays) and bool(np.all(b.mad >= 0))


class DailyLoop:
    def __init__(self, model_store, clock, steps: Steps, config: Optional[dict] = None,
                 calendar: Optional[dict] = None, challenger_hook: Optional[Callable[[Brain], None]] = None):
        self.ms, self.clock, self.steps = model_store, clock, steps
        self.cfg = {**DEFAULTS, **(config or {})}
        self.calendar = calendar
        self.challenger_hook = challenger_hook      # tests: e.g. corrupt the challenger's weights

    # ── KB ───────────────────────────────────────────────────────────────────
    def champion(self) -> tuple[Brain, Optional[dict]]:
        brain = Brain(self.calendar)
        kb = self.ms.load(KB)
        if kb is not None:
            brain.load_state_dict(kb["brain"])
        return brain, kb

    def event(self, kind: str, day: date, **details) -> None:
        self.ms.save(EVENTS, {"type": kind, "day": day.isoformat(), "at": self.clock.now().isoformat(),
                              **details})

    def _history(self, kb: Optional[dict]) -> dict:
        return (kb or {}).get("history", {"case_counts": [], "quiet_days": []})

    # ── the loop ─────────────────────────────────────────────────────────────
    def run(self, day: date) -> dict:
        timing, t = {}, time.perf_counter()

        def lap(name):
            nonlocal t
            now = time.perf_counter()
            timing[name] = round(now - t, 3)
            t = now

        self.event("daily_cycle_started", day)
        gate = self.steps.ingest(day)
        lap("ingest")
        champion, kb = self.champion()
        if kb is not None and date.fromisoformat(kb["day"]) >= day:
            return self._brief(day, gate, None, [], {"decision": "skipped", "reasons": ["day already processed"]},
                               timing, kb)
        dd = self.steps.day_input(day) if gate.get("passed") else None
        if dd is None:
            self.event("data_gate_failed", day, quality=gate.get("quality"), detail=gate.get("detail", ""))
            return self._brief(day, gate, None, [], {"decision": "no_learning",
                               "reasons": [f"data quality: {gate.get('quality', 'degraded')} — scored nothing, "
                                           "learned nothing; yesterday's knowledge stays in use"]}, timing, kb)

        # 2 SCORE with the champion / 3 ADAPT → challenger (one step does both: score before learn)
        challenger = copy.deepcopy(champion)
        res = challenger.step(dd)
        self.steps.write_scores(day, res.l1, res.l3)
        lap("score")
        signals = self.steps.signals(day)
        cases = self._cases(res, signals)
        scored = np.isfinite(res.l3.anomaly_score)
        # Volume check counts every instrument over the threshold (the case list is capped at the budget),
        # and only days on which L3 actually scored count as history (warm-up zeros would freeze the champion).
        n_cases = int(np.sum(np.nan_to_num(res.l3.anomaly_score, nan=0.0) > self.cfg["case_threshold"]))
        if self.challenger_hook:
            self.challenger_hook(challenger)
        lap("adapt")

        # 4 EVALUATE
        verdict = self._evaluate(day, dd, res, champion, challenger, kb, n_cases)
        lap("evaluate")

        # 5 PROMOTE
        hist = self._history(kb)
        if scored.any():
            counts = (hist["case_counts"] + [n_cases])[-20:]
            med = float(np.median(counts[:-1])) if len(counts) > 1 else float(n_cases)
            quiet = (hist["quiet_days"] + ([day.isoformat()] if n_cases <= med else []))[-self.cfg["quiet_days"]:]
        else:
            counts, quiet = hist["case_counts"], hist["quiet_days"]
        seed = verdict["benchmark"]["seed"]
        new_hist = {"case_counts": counts, "quiet_days": quiet}
        if verdict["decision"] == "promoted":
            self.ms.save(KB, {"day": day.isoformat(), "brain": challenger.state_dict(), "benchmark_seed": seed,
                              "history": new_hist}, meta={"day": day.isoformat(), "decision": "promoted"})
            self.event("challenger_promoted", day, metrics=verdict["metrics"])
        else:
            base = champion.state_dict() if kb is not None else Brain(self.calendar).state_dict()
            # keep the champion's knowledge; only advance the day and the history
            self.ms.save(KB, {"day": day.isoformat(), "brain": base, "benchmark_seed": seed, "history": new_hist},
                         meta={"day": day.isoformat(), "decision": "rejected"})
            self.event("challenger_rejected", day, reasons=verdict["reasons"], metrics=verdict["metrics"])
        lap("promote")
        self.ms.save(LAB, {"day": day.isoformat(), **verdict["metrics"], "decision": verdict["decision"],
                           "reasons": verdict["reasons"]})
        self._signal_counts = {}
        for s_ in signals:
            self._signal_counts[s_["detector"]] = self._signal_counts.get(s_["detector"], 0) + 1
        out = self._brief(day, gate, res, cases, verdict, timing, kb)
        lap("report")
        out["timing_s"] = timing
        return out

    def _cases(self, res, signals: list) -> list:
        """Interim transparent priority (Phase G replaces it): anomaly z + 2 × strongest detector score."""
        by_sym: dict = {}
        for s in signals:
            by_sym.setdefault(s["symbol"], []).append(s)
        out = []
        for i, sym in enumerate(res.l1.symbols):
            a = res.l3.anomaly_score[i]
            sig = by_sym.get(sym, [])
            det = max((s["score"] for s in sig), default=0.0)
            scored = a is not None and bool(np.isfinite(a))       # no score is "no score", not 0
            if (not scored or a < self.cfg["case_threshold"]) and not sig:
                continue
            a = float(a) if scored else None
            top = np.argsort(-res.l3.attribution[i])[:3]
            out.append({"symbol": sym, "case_priority": round((a or 0.0) + 2.0 * det, 4),
                        "anomaly_score": None if a is None else round(a, 4),
                        "detectors": [s["detector"] for s in sig],
                        "explanations": [s["explanation"] for s in sig],
                        "top_features": [FEATURES[j] for j in top if res.l3.attribution[i][j] > 0],
                        "regime": res.l1.regime})
        out.sort(key=lambda c: (-c["case_priority"], c["symbol"]))
        return out[: self.cfg["analyst_budget"]]

    def _evaluate(self, day, dd, res, champion, challenger, kb, n_cases) -> dict:
        cfg, reasons, metrics = self.cfg, [], {}
        seed = int(day.strftime("%Y%m%d")) * 1000 + len(self.ms.versions(KB))
        scores = np.nan_to_num(res.l3.anomaly_score, nan=0.0)
        quiet_rows = np.where(scores <= np.median(scores))[0]
        if not _state_ok(challenger):
            return {"decision": "rejected", "reasons": ["challenger state is corrupted (non-finite values)"],
                    "metrics": {"state_ok": False}, "benchmark": {"seed": seed}}
        prev = champion.l1.last_close    # both score the same injected day against yesterday's closes
        b_champ = run_benchmark(champion, dd, quiet_rows, seed, cfg["analyst_budget"], last_close=prev)
        b_chal = run_benchmark(challenger, dd, quiet_rows, seed, cfg["analyst_budget"], last_close=prev)
        rc, rh = b_champ["mean_recall_at_k"], b_chal["mean_recall_at_k"]
        metrics.update({"recall_champion": rc, "recall_challenger": rh, "benchmark_templates": b_chal["templates"]})
        if rc is not None and rh is not None and rh < rc - cfg["recall_tolerance"]:
            reasons.append(f"benchmark recall@{cfg['analyst_budget']} fell {rc:.2f} → {rh:.2f} "
                           f"(tolerance {cfg['recall_tolerance']:.2f})")
        nv = self.steps.verdict_count()
        metrics["verdicts"] = nv
        metrics["verdict_check"] = ("not applicable: no verdict head yet (build-prompt Phases 3–7)"
                                    if nv >= cfg["min_verdicts"] else f"not evaluated: {nv} < {cfg['min_verdicts']} verdicts")
        counts = self._history(kb)["case_counts"][-20:]
        metrics["cases_today"] = n_cases
        if len(counts) >= 5:
            med = float(np.median(counts))
            limit = cfg["volume_factor"] * max(med, 1.0)
            metrics["case_count_median_20d"] = med
            if n_cases > limit:
                reasons.append(f"case count {n_cases} > {cfg['volume_factor']:g}× 20-day median {med:g}")
        qd = self._history(kb)["quiet_days"][-cfg["quiet_days"]:]
        if qd:
            inputs = self.steps.quiet_inputs(qd)
            fa = lambda brain: float(np.mean(np.concatenate([np.nan_to_num(brain.l3.score_only(z, g), nan=0.0)
                                                              > cfg["case_threshold"] for z, g in inputs])))
            fc, fh = fa(champion), fa(challenger)
            metrics.update({"false_alert_champion": fc, "false_alert_challenger": fh, "quiet_days_used": len(qd)})
            if fh > fc + cfg["false_alert_tolerance"]:
                reasons.append(f"normal-day false-alert rate rose {fc:.3f} → {fh:.3f} on {len(qd)} quiet days")
        return {"decision": "rejected" if reasons else "promoted", "reasons": reasons, "metrics": metrics,
                "benchmark": {"seed": seed}}

    def _brief(self, day, gate, res, cases, verdict, timing, kb) -> dict:
        drift = {}
        if res is not None:
            drift = {"regime": res.l1.regime, "calendar_key": res.l1.calendar_key,
                     "z_caps": len(res.caps or []), "z_caps_sample": (res.caps or [])[:20],
                     "instruments_scored": int(np.isfinite(res.l3.anomaly_score).sum()),
                     "instruments": len(res.l1.symbols)}
        brief = {"day": day.isoformat(), "generated_at": self.clock.now().isoformat(),
                 "data_quality": gate.get("quality", "unknown"), "gate": gate, "cases": cases,
                 "decision": verdict["decision"], "reasons": verdict["reasons"],
                 "metrics": verdict.get("metrics", {}), "drift": drift, "timing_s": dict(timing),
                 "signals_by_detector": dict(sorted(getattr(self, "_signal_counts", {}).items())),
                 "benchmark_note": "Synthetic injection benchmark: a regression test, not real-world accuracy."}
        self.ms.save(BRIEFING, json.loads(json.dumps(brief, default=float)))
        return brief
