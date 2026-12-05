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
    5 PROMOTE   not worse beyond tolerance on every check → new KB version; else keep champion.
                not_evaluable (L3 scored nothing, or champion and challenger measure the same): the champion
                stays, and the challenger keeps learning in kb["candidate"] until it can be judged
    6 REPORT    drift report + Daily Briefing

Ports only: ModelStore (KB versions, events, briefings) and Clock. Data
access is injected as `steps` by the service layer. Never acts externally.
KB entries: kb (promoted states), kb_events, daily_briefing, model_lab.
"""
from __future__ import annotations

import bisect
import copy
import json
import time
from dataclasses import dataclass
from datetime import date
from typing import Callable, Optional

import numpy as np

from app.nirikshak_ai.anomaly import AnomalyEngine
from app.nirikshak_ai.anomaly.engine import DEFAULT_FUSION
from app.nirikshak_ai.anomaly.inputs import L3_FEATURES, prepare
from app.nirikshak_ai.normality import NormalityEngine
from app.nirikshak_ai.normality.features import LABELS
from app.nirikshak_ai.benchmark import NOT_FOR_PROMOTION, medium_recall, run_benchmark, run_multiday


def _table(templates: dict) -> dict:
    """Compact benchmark result: recall@20/50/100 and median rank per template and strength."""
    out = {}
    for t, v in templates.items():
        keys = ("recall@20", "recall@50", "recall@100", "median_rank")
        out[t] = {s: {**{k: r[k] for k in keys}, **({"case": {k: r["case"][k] for k in keys}} if "case" in r else {})}
                  for s, r in v.items() if isinstance(r, dict)}
        if "note" in v:
            out[t]["note"] = v["note"]
    return out


def _rank_within_day(cases: list) -> None:
    """
    case_priority = share of the day's cases ranked below this one (ties share it), so the top cases stay apart when
    the fused score saturates (many at 0.5 or 0.99). Order: fused score, then number of patterns, best detector score,
    anomaly z. The fused score is kept as fused_score.
    """
    key = lambda c: (c["case_priority"], len(set(c["detectors"])), max(c["detector_scores"], default=0.0),
                     -np.inf if c["anomaly_z"] is None else c["anomaly_z"])
    keys = sorted(key(c) for c in cases)
    for c in cases:
        k = key(c)
        below = bisect.bisect_left(keys, k)
        ties = bisect.bisect_right(keys, k) - below
        c["fused_score"] = c["case_priority"]
        c["case_priority"] = round((below + (ties - 1) / 2) / max(len(cases) - 1, 1), 4) if len(cases) > 1 else 1.0


def _same(metrics: dict) -> bool:
    """
    True when the measures that decide promotion (medium recall@100 on the case list and on L3, quiet-day false
    alerts) are equal at the 3 decimals Model Lab shows: nothing can tell champion and challenger apart.
    """
    r = lambda x: None if x is None else round(float(x), 3)
    return all(r(metrics.get(f"{m}_champion")) == r(metrics.get(f"{m}_challenger")) for m in ("recall", "recall_l3", "false_alert"))



KB, EVENTS, BRIEFING, LAB = "kb", "kb_events", "daily_briefing", "model_lab"
DEFAULTS = {"analyst_budget": 20, "max_pattern_share": 0.3, "case_threshold": 3.0, "recall_tolerance": 0.05, "multiday_every": 5,
            "false_alert_tolerance": 0.01, "volume_factor": 3.0, "min_verdicts": 30, "quiet_days": 10}


class Brain:
    """L1 + L3 together: one step = score with the current state, then learn."""

    def __init__(self, calendar: Optional[dict] = None, fusion: str = DEFAULT_FUSION):
        self.l1 = NormalityEngine(calendar=calendar)
        self.l3 = AnomalyEngine(fusion=fusion)

    def step(self, dd):
        r1 = self.l1.step(dd)
        # L1 residuals + CUSUM persistence; warm-up mask + ±10 cap, NaN stays NaN
        x, caps = prepare(r1.symbols, np.hstack([r1.peer_z, r1.cusum]), np.hstack([r1.n_obs, r1.cusum_n]))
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
    recent_inputs: Callable[[date, int], list] = lambda day, n: []   # DayData of the n learnable days before day
    case_signals: Optional[Callable] = None          # (DayData, L1 result) → L2 signals computable on EOD data
    fusion_weights: Optional[Callable[[], dict]] = None   # current L5 fusion weights (learned from verdicts) or fixed
    near_miss_sink: Optional[Callable[[list], None]] = None   # stores near-misses from the REAL day's EOD rule checks
    # day → {"components": {fusion component: {symbol: value}}, "summary": for the briefing, "timing": {step: …}}
    intelligence: Optional[Callable[[date], dict]] = None
    out_of_scope: Optional[Callable[[date], set]] = None   # symbols never on the case list (ETFs, other non-equity)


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
        self._intel: dict = {}
        self.challenger_hook = challenger_hook      # tests: e.g. corrupt the challenger's weights

    def _fusion_weights(self) -> dict:
        from app.nirikshak_ai.fusion import FIXED
        try:
            return (self.steps.fusion_weights or (lambda: FIXED))() or FIXED
        except Exception:          # the AI DB may be unreachable: the fixed formula still ranks
            return FIXED

    # ── KB ───────────────────────────────────────────────────────────────────
    def champion(self) -> tuple[Brain, Optional[dict]]:
        kb = self.ms.load(KB)
        return self._new_brain(kb["brain"] if kb is not None else None), kb

    def _last_version(self) -> int:
        """Newest KB version number (= the count before retention pruned old versions)."""
        vs = self.ms.versions(KB)
        return vs[-1] if vs else 0

    def event(self, kind: str, day: date, **details) -> None:
        self.ms.save(EVENTS, {"type": kind, "day": day.isoformat(), "at": self.clock.now().isoformat(),
                              **details})

    def _new_brain(self, state: Optional[dict] = None) -> Brain:
        brain = Brain(self.calendar, fusion=self.cfg.get("l3_fusion", DEFAULT_FUSION))
        if state is not None:
            brain.load_state_dict(state)
        return brain

    def warm_start(self, days: list, on_day: Optional[Callable] = None) -> dict:
        """
        Learn L1 and L3 from stored days (oldest first) into a new KB version, scoring each day before learning it.
        No alerts, no benchmark, no promotion decision. on_day(i, n, dd, step) reports progress.
        """
        brain, hist, last, scored_days = self._new_brain(), {"case_counts": [], "quiet_days": []}, None, 0
        for i, day in enumerate(days, 1):
            dd = self.steps.day_input(day)
            if dd is None:
                continue
            res = brain.step(dd)
            self.steps.write_scores(day, res.l1, res.l3)
            hist, last = self._add_day(hist, res, day), day
            scored_days += bool(np.isfinite(res.l3.anomaly_z).any())
            if on_day is not None:
                on_day(i, len(days), dd, res)
        if last is None:
            raise ValueError("no stored trading days to learn from")
        hist["lineage"] = [[last.isoformat(), self._last_version() + 1]]
        self.ms.save(KB, {"day": last.isoformat(), "brain": brain.state_dict(), "benchmark_seed": None, "history": hist},
                     meta={"day": last.isoformat(), "decision": "warm_start"})
        out = {"days_learned": len(days), "days_scored": scored_days, "last_day": last.isoformat(),
               "instruments_scored": int(np.isfinite(res.l3.anomaly_score).sum())}
        self.event("warm_start", last, **out)
        return out

    def _n_cases(self, res) -> int:
        return int(np.sum(np.nan_to_num(res.l3.anomaly_z, nan=0.0) > self.cfg["case_threshold"]))

    def _add_day(self, hist: dict, res, day: date) -> dict:
        """Case-count history (last 20) and quiet days. Only days on which L3 scored count (warm-up zeros would
        freeze the champion)."""
        if not np.isfinite(res.l3.anomaly_z).any():
            return {"case_counts": hist["case_counts"], "quiet_days": hist["quiet_days"]}
        n = self._n_cases(res)
        counts = (hist["case_counts"] + [n])[-20:]
        med = float(np.median(counts[:-1])) if len(counts) > 1 else float(n)
        return {"case_counts": counts,
                "quiet_days": (hist["quiet_days"] + ([day.isoformat()] if n <= med else []))[-self.cfg["quiet_days"]:]}

    def _history(self, kb: Optional[dict]) -> dict:
        return (kb or {}).get("history", {"case_counts": [], "quiet_days": []})

    # ── the loop ─────────────────────────────────────────────────────────────
    def run(self, day: date) -> dict:
        timing, t = {}, time.perf_counter()
        self._unexplained, self._intel = [], {}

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
        candidate = (kb or {}).get("candidate")          # still learning, not yet judged
        challenger = copy.deepcopy(champion) if candidate is None else self._new_brain(candidate)
        res = challenger.step(dd)
        self._champion_scores = bool(np.isfinite(res.l3.anomaly_z).any())   # the challenger is a copy of the champion
        if candidate is not None:                        # a champion that can score stays the one that scores
            own = copy.deepcopy(champion).step(dd)
            self._champion_scores = bool(np.isfinite(own.l3.anomaly_z).any())
            if self._champion_scores:
                res = own
        self.steps.write_scores(day, res.l1, res.l3)
        lap("score")
        signals = list(self.steps.signals(day))
        if self.steps.case_signals is not None:            # EOD rule checks (e.g. basis_distortion) on today's data
            seen = {(s["symbol"], s["detector"]) for s in signals}
            from app.detection import near_miss       # real day only: benchmark copies never capture
            with near_miss.capture() as near:
                real_day = list(self.steps.case_signals(dd, res.l1))
            if near and self.steps.near_miss_sink is not None:
                self.steps.near_miss_sink(near)
            for s in real_day:
                if (s["symbol"], s["detector"]) not in seen:
                    signals.append(s)
        lap("detect")
        self._intel = self.steps.intelligence(day) if self.steps.intelligence is not None else {}
        lap("intelligence")
        timing.update(self._intel.get("timing", {}))
        cases = self._cases(res, signals, self.steps.out_of_scope(day) if self.steps.out_of_scope else ())
        n_cases = self._n_cases(res)      # every instrument over the threshold (the case list is capped at the budget)
        if self.challenger_hook:
            self.challenger_hook(challenger)
        lap("adapt")

        # 4 EVALUATE
        verdict = self._evaluate(day, dd, res, champion, challenger, kb, n_cases)
        lap("evaluate")

        # 5 PROMOTE
        seed = verdict["benchmark"]["seed"]
        lineage = (self._history(kb).get("lineage", []) + [[day.isoformat(), self._last_version() + 1]])[-20:]
        new_hist = {**self._add_day(self._history(kb), res, day), "lineage": lineage}
        if verdict["decision"] == "promoted":
            self.ms.save(KB, {"day": day.isoformat(), "brain": challenger.state_dict(), "benchmark_seed": seed,
                              "history": new_hist}, meta={"day": day.isoformat(), "decision": "promoted"})
            self.event("challenger_promoted", day, metrics=verdict["metrics"])
        else:
            # keep the champion's knowledge; only advance the day and the history
            state = {"day": day.isoformat(), "brain": champion.state_dict(), "benchmark_seed": seed, "history": new_hist}
            if verdict["decision"] == "not_evaluable":
                state["candidate"] = challenger.state_dict()
            self.ms.save(KB, state, meta={"day": day.isoformat(), "decision": verdict["decision"]})
            self.event(f"challenger_{verdict['decision']}", day, reasons=verdict["reasons"], metrics=verdict["metrics"])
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

    def _cases(self, res, signals: list, skip=()) -> list:
        """
        A case = coverage-weighted anomaly z above case_threshold, or a public-data detector hit.
        case_priority = fusion.py over detector, anomaly and CUSUM components (no verdict/weak head for an
        instrument-day), with the breakdown of which layer contributed how much.
        """
        from app.nirikshak_ai import fusion as fu
        weights = self._fusion_weights()
        by_sym: dict = {}
        for s in signals:
            by_sym.setdefault(s["symbol"], []).append(s)
        out = []
        for i, sym in enumerate(res.l1.symbols):
            if sym in skip:
                continue
            a, z = res.l3.anomaly_score[i], res.l3.anomaly_z[i]
            sig = by_sym.get(sym, [])
            det = max((s["score"] for s in sig), default=0.0)
            scored = bool(np.isfinite(a)) and bool(np.isfinite(z))   # no score is "no score", not 0
            if (not scored or z <= self.cfg["case_threshold"]) and not sig:
                continue
            a, z = (float(a), float(z)) if scored else (None, None)
            top = np.argsort(-res.l3.attribution[i])[:3]
            comp = fu.components(detector=det, anomaly=a,
                                 cusum={c: float(res.l1.cusum[i, k]) for k, c in enumerate(fu.CUSUM_NAMES)}
                                 if res.l1.cusum is not None else None,
                                 **{c: v.get(sym) for c, v in self._intel.get("components", {}).items()})
            prio, breakdown = fu.priority(comp, weights)
            out.append({"symbol": sym, "case_priority": round(prio, 4), "priority_breakdown": breakdown,
                        "anomaly_score": None if a is None else round(a, 4),
                        "anomaly_z": None if z is None else round(z, 3),
                        "detectors": [s["detector"] for s in sig],
                        "detector_scores": [float(s["score"]) for s in sig],
                        "explanations": [s["explanation"] for s in sig],
                        "detector_days": [s.get("day") for s in sig],
                        "clients_counts": [(s.get("evidence") or {}).get("clients_count") for s in sig],
                        "top_features": [LABELS.get(L3_FEATURES[j], L3_FEATURES[j]) for j in top
                                         if res.l3.attribution[i][j] > 0],
                        "score_source": (res.l3.winner[i] if res.l3.winner else ""),
                        "driver": (res.l3.driver[i] if res.l3.driver else ""),
                        "regime": res.l1.regime})
        _rank_within_day(out)
        out.sort(key=lambda c: (-c["case_priority"], c["symbol"]))
        # high L3 anomaly that no L2 detector explains: input to emerging-pattern discovery (Phase H)
        self._unexplained = sorted(c["symbol"] for c in out if not c["detectors"] and c["anomaly_z"] is not None
                                   and c["anomaly_z"] > self.cfg["case_threshold"])
        return self._diverse(out)

    def _diverse(self, cases: list) -> list:
        """The analyst budget, with at most `max_pattern_share` of the places for any one pattern."""
        budget = self.cfg["analyst_budget"]
        limit, used, out = max(1, int(budget * self.cfg["max_pattern_share"])), {}, []
        for c in cases:
            patterns = set(c["detectors"]) or {"l3_anomaly"}         # a case takes a place for each of its patterns
            if len(out) < budget and all(used.get(p, 0) < limit for p in patterns):
                used.update({p: used.get(p, 0) + 1 for p in patterns})
                out.append(c)
        return out

    def _evaluate(self, day, dd, res, champion, challenger, kb, n_cases) -> dict:
        cfg, reasons, metrics = self.cfg, [], {}
        seed = int(day.strftime("%Y%m%d")) * 1000 + self._last_version()
        scores = np.nan_to_num(res.l3.anomaly_z, nan=0.0)
        quiet_rows = np.where(scores <= np.median(scores))[0]
        if not _state_ok(challenger):
            return {"decision": "rejected", "reasons": ["challenger state is corrupted (non-finite values)"],
                    "metrics": {"state_ok": False}, "benchmark": {"seed": seed}}
        prev = champion.l1.last_close    # both score the same injected day against yesterday's closes
        kw = {"case_signals": self.steps.case_signals, "case_threshold": cfg["case_threshold"], "last_close": prev,
              "fusion_weights": self._fusion_weights()}
        b_champ = run_benchmark(champion, dd, quiet_rows, seed, strengths=("medium",), **kw)
        b_chal = run_benchmark(challenger, dd, quiet_rows, seed, **kw)                 # weak/medium/strong
        rc, rh = medium_recall(b_champ), medium_recall(b_chal)
        metrics.update({"recall_champion": rc, "recall_challenger": rh,
                        "recall_metric": "medium recall@100 on the case list",
                        "recall_l3_champion": medium_recall(b_champ, on="l3"),
                        "recall_l3_challenger": medium_recall(b_chal, on="l3"),
                        "benchmark": _table(b_chal["templates"]), "benchmark_champion": _table(b_champ["templates"])})
        if rc is not None and rh is not None and rh < rc - cfg["recall_tolerance"]:
            reasons.append(f"benchmark medium-strength recall@100 (case list) fell {rc:.2f} → {rh:.2f} "
                           f"(tolerance {cfg['recall_tolerance']:.2f})")
        every = int(cfg.get("multiday_every", 5))
        lineage = self._history(kb).get("lineage", [])
        if every and self._last_version() % every == 0 and len(lineage) >= 13:
            start_day, start_v = lineage[-13]
            start = Brain(self.calendar, fusion=self.cfg.get("l3_fusion", DEFAULT_FUSION))
            start.load_state_dict(self.ms.load(KB, start_v)["brain"])
            past = self.steps.recent_inputs(day, 12)
            if len(past) == 12:
                metrics["benchmark_multiday"] = _table(run_multiday(
                    start, past + [dd], seed, case_signals=self.steps.case_signals,
                    case_threshold=cfg["case_threshold"], fusion_weights=self._fusion_weights())["templates"])
                metrics["benchmark_multiday_note"] = (f"reported, not used for promotion; trajectory injected into the "
                                                      f"real days after {start_day} with the champion lineage")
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
        n_scored = int(np.isfinite(res.l3.anomaly_z).sum())
        if n_scored == 0:
            decision, reasons = "not_evaluable", [f"the anomaly models scored 0 of {len(res.l1.symbols)} instruments "
                                                  "(still warming up); the champion stays"]
        elif reasons:
            decision = "rejected"
        elif _same(metrics) and getattr(self, "_champion_scores", True):     # a champion that can't score has nothing to keep
            decision, reasons = "not_evaluable", ["champion and challenger measured exactly the same on every check; "
                                                  "the champion stays"]
        else:
            decision = "promoted"
            metrics["cold_start"] = _same(metrics)       # an equal challenger replaced a champion that couldn't score
        return {"decision": decision, "reasons": reasons, "metrics": metrics, "benchmark": {"seed": seed}}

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
                 "unexplained": list(getattr(self, "_unexplained", [])),
                 "intelligence": self._intel.get("summary", {}),
                 "benchmark_note": "Synthetic injection benchmark: a regression test, not real-world accuracy."}
        self.ms.save(BRIEFING, json.loads(json.dumps(brief, default=float)))
        return brief
