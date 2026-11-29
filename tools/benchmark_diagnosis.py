"""
Diagnose the synthetic injection benchmark on REAL days (in memory only: no KB, no replay outputs).

    NIRIKSHAK_DATA_DIR=var/nirikshak python -m tools.benchmark_diagnosis OUT.json [n_days] [n_samples]

Steps a fresh Brain (L1 + L3) through the first `n_days` real trading days that passed the gate.
On `n_samples` evenly spaced days after a 60-day warm-up it reports, per template:
  recall at K = 20, 50, 100 and the median rank of the injected instruments,
  the same with the OI-change and basis features switched off (NaN for every instrument),
  and how big each injection is against the feature's real cross-sectional spread that day
  (injected rows' peer z vs the median |peer z| and the 99th percentile of the real rows).
"""
from __future__ import annotations

import copy
import json
import sys
from dataclasses import replace

import numpy as np

from app.ingest.quality import learnable_days
from app.ingest.state import IngestState
from app.nirikshak_ai.benchmark import TEMPLATES, _score_copy, inject, run_benchmark
from app.nirikshak_ai.daily_loop import Brain
from app.nirikshak_ai.normality import FEATURES
from app.platform.profile import build_platform
from app.services import normality_service

KS = (20, 50, 100)
AFFECTED = {"pump": ("log_return", "log_volume", "delivery_pct", "log_turnover"),
            "volume_delivery": ("log_volume", "delivery_pct", "log_turnover"),
            "oi_concentration": ("oi_change",), "pinning": ("range", "log_volume"),
            "basis_distortion": ("basis",)}


def _no_fo(dd):
    nan = np.full(len(dd.symbols), np.nan)
    return replace(dd, oi_change=nan.copy(), basis=nan.copy())


def _recalls(bench) -> dict:
    out = {}
    for t, v in bench["templates"].items():
        if v.get("ranks") is None:
            out[t] = None
            continue
        r = np.array(v["ranks"])
        out[t] = {**{f"recall@{k}": float(np.mean(r <= k)) for k in KS}, "median_rank": float(np.median(r)),
                  "of": v["n_instruments"]}
    return out


def _sizes(brain, dd, bench, last_close) -> dict:
    """Peer z of the injected rows (feature by feature) vs the real rows' spread."""
    out = {}
    for t, v in bench["templates"].items():
        if v.get("rows") is None:
            continue
        rows = np.array(v["rows"])
        clone = copy.deepcopy(brain)
        clone.l1.last_day = clone.l3.last_day = None
        clone.l1.last_close = dict(last_close)
        pz = clone.l1.step(inject(dd, rows, t)).peer_z
        rest = np.setdiff1d(np.arange(len(dd.symbols)), rows)
        out[t] = {}
        for f in AFFECTED[t]:
            j = FEATURES.index(f)
            real = np.abs(pz[rest, j][np.isfinite(pz[rest, j])])
            inj = pz[rows, j][np.isfinite(pz[rows, j])]
            out[t][f] = {"injected_median_pz": float(np.median(inj)) if len(inj) else None,
                         "real_median_abs_pz": float(np.median(real)) if len(real) else None,
                         "real_p99_abs_pz": float(np.percentile(real, 99)) if len(real) else None}
    return out


def main():
    out_path = sys.argv[1]
    n_days = int(sys.argv[2]) if len(sys.argv) > 2 else 160
    n_samples = int(sys.argv[3]) if len(sys.argv) > 3 else 20
    p = build_platform()
    days = learnable_days(IngestState(p.data_dir), min(p.market_store.dates("cm_bhavcopy")),
                          max(p.market_store.dates("cm_bhavcopy")))[:n_days]
    sample = set(days[60::max(1, (len(days) - 60) // n_samples)][:n_samples])
    brain = Brain(normality_service.calendar_config(p.data_dir))
    report = []
    for d in days:
        dd = normality_service.build_day_data(p.market_store, d)
        if d in sample:
            prev = dict(brain.l1.last_close)
            scores = np.nan_to_num(_score_copy(brain, dd, prev), nan=0.0)
            quiet = np.where(scores <= np.median(scores))[0]
            seed = int(d.strftime("%Y%m%d"))
            b_all = run_benchmark(brain, dd, quiet, seed, k=max(KS), last_close=prev)
            b_off = run_benchmark(brain, _no_fo(dd), quiet, seed, k=max(KS), last_close=prev)
            top = np.argsort(-scores)[:5]
            report.append({"day": d.isoformat(), "instruments": len(dd.symbols),
                           "fo_instruments": int(np.isfinite(dd.basis).sum()),
                           "real_top5_scores": [round(float(scores[i]), 2) for i in top],
                           "with_fo": _recalls(b_all), "without_oi_basis": _recalls(b_off),
                           "injection_size": _sizes(brain, dd, b_all, prev)})
            print(d, "done", flush=True)
        brain.step(dd)
    p.job_runner.shutdown()
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"days": [x.isoformat() for x in days], "samples": report}, f, indent=1)
    print("wrote", out_path)


if __name__ == "__main__":
    main()
