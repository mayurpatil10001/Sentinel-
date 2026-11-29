"""
Benchmark on REAL days, in memory only (no KB, no replay outputs, no downloads).

    NIRIKSHAK_DATA_DIR=var/nirikshak python -m tools.benchmark_diagnosis OUT.json [n_days] [n_samples]

Three models are stepped side by side through the first `n_days` gate-passed real days, identical in L1:
"mean_z" (old: plain average of the model z's), "coverage_percentile" (daily percentile per model,
coverage-weighted) and "coverage_robust_z" (new: daily robust z per model, coverage-weighted, max with the
single-feature specialist, CUSUM persistence features in L3). On `n_samples` evenly spaced days after a 60-day warm-up, both run the same benchmark:
single-day templates at weak / medium / strong (3σ / 5σ / 8σ of the real spread) and the multi-day
templates injected into the 13 preceding real days. Injections are SYNTHETIC.
"""
from __future__ import annotations

import copy
import json
import sys
from collections import deque

import numpy as np

from app.ingest.quality import learnable_days
from app.ingest.state import IngestState
from app.nirikshak_ai.benchmark import _score_copy, run_benchmark, run_multiday
from app.nirikshak_ai.daily_loop import Brain, _table
from app.platform.profile import build_platform
from app.services import normality_service

FUSIONS = ("mean_z", "coverage_percentile", "coverage_robust_z", "empirical")   # simplest first
HISTORY = 13


def main():
    out_path = sys.argv[1]
    n_days = int(sys.argv[2]) if len(sys.argv) > 2 else 200
    n_samples = int(sys.argv[3]) if len(sys.argv) > 3 else 20
    p = build_platform()
    stored = p.market_store.dates("cm_bhavcopy")
    days = learnable_days(IngestState(p.data_dir), stored[0], stored[-1])[:n_days]
    step = max(1, (len(days) - 60) // n_samples)
    sample_idx = list(range(60, len(days), step))[:n_samples]
    snap_at = {i - HISTORY: i for i in sample_idx}               # model state before the 13-day trajectory
    cal = normality_service.calendar_config(p.data_dir)
    brains = {f: Brain(cal, fusion=f) for f in FUSIONS}
    from app.services.case_signals import make_case_signals
    signals = make_case_signals(cal)
    thr = 3.0
    snaps: dict = {}
    recent: deque = deque(maxlen=HISTORY - 1)
    report = []
    for i, d in enumerate(days):
        dd = normality_service.build_day_data(p.market_store, d)
        if i in snap_at:
            snaps[snap_at[i]] = {f: copy.deepcopy(b) for f, b in brains.items()}
        if i in sample_idx:
            row = {"day": d.isoformat(), "instruments": len(dd.symbols),
                   "fo_instruments": int(np.isfinite(dd.basis).sum())}
            seed = int(d.strftime("%Y%m%d"))
            for f, b in brains.items():
                prev = dict(b.l1.last_close)
                z = np.nan_to_num(_score_copy(b, dd, prev), nan=0.0)
                quiet = np.where(z <= np.median(z))[0]
                single = run_benchmark(b, dd, quiet, seed, last_close=prev, case_signals=signals, case_threshold=thr)
                multi = (run_multiday(snaps[i][f], list(recent) + [dd], seed, case_signals=signals, case_threshold=thr)
                         if i in snaps and len(recent) == HISTORY - 1 else {"templates": {}})
                row[f] = {"single": _table(single["templates"]), "multi": _table(multi["templates"])}
            snaps.pop(i, None)
            report.append(row)
            print(d, "done", flush=True)
        for b in brains.values():
            b.step(dd)
        recent.append(dd)
    p.job_runner.shutdown()
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"fusions": FUSIONS, "samples": report}, fh, indent=1)
    print("wrote", out_path)


if __name__ == "__main__":
    main()
