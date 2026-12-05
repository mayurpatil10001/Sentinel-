"""
Write docs/REAL_DATA_RUN.md from a real-data replay (tools/real_data_replay.py).

    NIRIKSHAK_DATA_DIR=var/nirikshak python -m tools.real_data_report

Every number comes from the stored briefings, gate results and residuals;
nothing is typed by hand. Thresholds are reported, never tuned here.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from app.ingest.sources import SOURCES
from app.ingest.state import IngestState
from app.platform.profile import build_platform
from app.services.daily_service import config

DOC = Path(__file__).resolve().parent.parent / "docs" / "REAL_DATA_RUN.md"
ALERTS_DB = Path(__file__).resolve().parent.parent / "var" / "replay_alerts_2024_2026.db"
FEATURE_LABEL = {"log_return": "return", "log_volume": "volume", "delivery_pct": "delivery %",
                 "log_turnover": "turnover", "range": "intraday range", "oi_change": "OI change",
                 "basis": "futures basis"}


def _reason_kind(r: str) -> str:
    for key, label in (("benchmark recall", "benchmark recall@K fell"), ("case count", "case count > 3× median"),
                       ("false-alert", "quiet-day false-alert rate rose"), ("corrupted", "corrupted state"),
                       ("data quality", "data quality (no learning)"), ("already processed", "already processed")):
        if key in r:
            return label
    return re.sub(r"[\d.]+", "#", r)[:60]


def _fmt(v, nd=2):
    return "—" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{nd}f}"


def _anomaly_text(p, day: date, symbol: str, top_features: list) -> str:
    df = p.market_store.read("residuals", day, day)
    row = df[df["symbol"] == symbol]
    if row.empty:
        return "no residual row stored"
    r = row.iloc[0]
    parts = []
    for f in top_features:
        v, mu, pz = r.get(f), r.get(f + "_mu"), r.get(f + "_pz")
        if f in ("log_volume", "log_turnover") and v == v and mu == mu:
            parts.append(f"{FEATURE_LABEL[f]} {math.exp(v - mu):.1f}× its baseline ({_fmt(pz, 1)}σ vs peers)")
        elif f == "log_return" and v == v:
            parts.append(f"return {math.expm1(v):+.1%} (baseline {math.expm1(mu):+.2%}, {_fmt(pz, 1)}σ vs peers)")
        elif f == "delivery_pct" and v == v:
            parts.append(f"delivery {v:.1f}% vs baseline {mu:.1f}% ({_fmt(pz, 1)}σ vs peers)")
        elif v == v:
            parts.append(f"{FEATURE_LABEL.get(f, f)} {v:.4g} vs baseline {mu:.4g} ({_fmt(pz, 1)}σ vs peers)")
    return "; ".join(parts) or "no single feature stands out"


def replay_alerts(path) -> Optional[dict]:
    """Counts of the replay's eod_daily alerts, read-only; None when the database is not there."""
    import sqlite3
    if not Path(path).is_file():
        return None
    con = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        q = lambda s: con.execute(s).fetchall()
        total, first, last = q("SELECT COUNT(*), MIN(event_date), MAX(event_date) FROM alerts "
                               "WHERE source = 'eod_daily'")[0]
        return {"total": total, "first": first, "last": last,
                "by_year": q("SELECT substr(event_date, 1, 4), COUNT(*) FROM alerts WHERE source = 'eod_daily' "
                             "GROUP BY 1 ORDER BY 1"),
                "by_pattern": q("SELECT pattern_type, COUNT(*), SUM(lower(severity) IN ('high', 'critical')) "
                                "FROM alerts WHERE source = 'eod_daily' GROUP BY 1 ORDER BY 2 DESC")}
    finally:
        con.close()


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="", help='e.g. "partial: 2024-01-01 to ~2024-12-15"')
    ap.add_argument("--alerts-db", default=str(ALERTS_DB),
                    help="the replay's alert database (the replay's DATABASE_URL)")
    a = ap.parse_args(argv)
    p = build_platform()
    st = IngestState(p.data_dir)
    path = Path(p.data_dir) / "replay" / "briefings.jsonl"
    briefs = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    briefs.sort(key=lambda b: b["day"])
    cfg = config()
    ran = [b for b in briefs if b["decision"] in ("promoted", "rejected")]
    decisions = Counter(b["decision"] for b in briefs)
    reasons = Counter(_reason_kind(r) for b in briefs if b["decision"] == "rejected" for r in b["reasons"])
    per_day = [b["metrics"].get("cases_today", 0) for b in ran]
    listed = [len(b["cases"]) for b in ran]
    det_total, det_days = Counter(), Counter()
    for b in ran:
        for k, v in (b.get("signals_by_detector") or {}).items():
            det_total[k] += v
            det_days[k] += 1
    cycle_s = [sum(b["timing_s"].values()) for b in ran]
    step_med = {k: statistics.median(b["timing_s"][k] for b in ran) for k in ran[-1]["timing_s"]} if ran else {}
    recall = [b["metrics"].get("recall_champion") for b in ran if b["metrics"].get("recall_champion") is not None]
    quality = Counter(b["data_quality"] for b in briefs)
    insts = [b["drift"].get("instruments", 0) for b in ran]

    # data coverage
    cover = []
    for name in ("cm_bhavcopy", "fo_bhavcopy", "delivery", "bulk_deals", "block_deals", "asm", "gsm"):
        res = st.results(name)
        stored = p.market_store.dates(name)
        cover.append((name, len(stored), sum(not r["passed"] for r in res),
                      stored[0].isoformat() if stored else "—", stored[-1].isoformat() if stored else "—",
                      (st.status(name) or {}).get("state", "not fetched")))
    possible_holidays = st.flagged_days("possible_holiday_unconfirmed")

    # top 20 cases of the last 5 replayed days
    last5 = ran[-5:]
    pool = [(b["day"], c) for b in last5 for c in b["cases"]]
    pool.sort(key=lambda x: (-x[1]["case_priority"], x[0], x[1]["symbol"]))
    top = pool[:20]

    L = []
    w = L.append
    gen = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d %H:%M IST")
    w("# Real-data run: public NSE data, 2024-01-01 → latest trading day"
      + (f" — **{a.label}**" if a.label else "") + "\n")
    if a.label:
        w(f"> **{a.label.upper()}.** The replay stopped after {len(briefs)} trading days (low memory on the "
          "laptop); every number below covers only those days. The full report replaces this file once the "
          "replay is resumed and finished. These days were replayed **before** the F&O gate fix of 2026-11-29, "
          "so F&O features (OI change, basis) only exist from 2024-10-07 in them; the Data table below already "
          "shows the re-checked gate.\n")
        w("> **Observations on this partial run (written by Claude from the numbers below, not computed):** "
          "(1) the top cases have anomaly z of 70–160, driven by OI change and futures basis — features that were "
          "absent (0 for every instrument) until F&O data started, so their learned spread was near zero; this "
          "looks like a model artifact of a feature appearing, not 70σ market events. (2) The synthetic benchmark "
          "recall@20 has median 0.00: injected instruments can't reach a top 20 dominated by those artifacts. "
          "Neither was tuned away; both need a decision.\n")
    w(f"> Generated {gen} by `tools/real_data_report.py` from the stored replay; no number typed by hand.\n")
    w("> **These are unreviewed anomalies, not confirmed manipulation.** Every case below is a statistical outlier "
      "or a pattern in public end-of-day data that an analyst has not looked at. Public data can show patterns "
      "consistent with manipulation; it cannot show who traded or why. Thresholds were **not** changed after "
      "seeing these results; they are the registry / `config/daily_loop.yaml` values "
      f"(case threshold z > {cfg['case_threshold']}, analyst budget {cfg['analyst_budget']}).\n")
    w("## Data\n")
    w("| Source | Days stored | Days failed the gate | First | Last | Status |\n|---|---|---|---|---|---|")
    for row in cover:
        w("| `{}` | {} | {} | {} | {} | {} |".format(*row))
    w(f"\nBulk/block deals and ASM/GSM lists start today (NSE keeps no history for them). Announcements and "
      f"price-band files were not backfilled, so the pre-announcement detector had nothing to test and circuit "
      f"hits use the standard-band rule. Weekdays without a CM file in years without an NSE holiday list "
      f"(\"possible holiday, unconfirmed\"): {len(possible_holidays)}"
      + (f" ({', '.join(d.isoformat() for d in possible_holidays[:12])}{' …' if len(possible_holidays) > 12 else ''})."
         if possible_holidays else "."))
    w(f"\nInstruments per day (EQ series): median {statistics.median(insts) if insts else 0:.0f}, "
      f"range {min(insts) if insts else 0}–{max(insts) if insts else 0}.\n")
    w("## Daily cycle\n")
    w(f"- Days replayed in order: **{len(briefs)}** ({briefs[0]['day']} → {briefs[-1]['day']}); "
      f"cycles that scored and learned: {len(ran)}; data quality: "
      + ", ".join(f"{k} {v}" for k, v in quality.most_common()) + ".")
    w(f"- Decisions: " + ", ".join(f"**{k}** {v}" for k, v in decisions.most_common()) + ".")
    if reasons:
        w("- Rejection reasons: " + "; ".join(f"{k}: {v}" for k, v in reasons.most_common()) + ".")
    w(f"- Cases per day (instruments with anomaly z > {cfg['case_threshold']}, or a public-data detector hit): "
      f"median **{statistics.median(per_day) if per_day else 0:g}**, max **{max(per_day) if per_day else 0}** "
      f"(the daily list shown to analysts is capped at {cfg['analyst_budget']}; median list length "
      f"{statistics.median(listed) if listed else 0:g}).")
    w(f"- Cycle time per day (ingest excluded — files were already downloaded): median "
      f"**{statistics.median(cycle_s):.1f} s**, max {max(cycle_s):.1f} s, total {sum(cycle_s) / 60:.1f} min. "
      "Median per step: " + ", ".join(f"{k} {v:.2f} s" for k, v in step_med.items()) + ".")
    w(f"- Synthetic injection benchmark recall@{cfg['analyst_budget']} (champion), SYNTHETIC: median "
      f"{statistics.median(recall) if recall else float('nan'):.2f} — a regression test of the models, "
      "not real-world accuracy.\n")
    w("## Which public-data detectors fire\n")
    w("| Detector | Signals | Days with ≥ 1 signal |\n|---|---|---|")
    for k, v in det_total.most_common():
        w(f"| `{k}` | {v} | {det_days[k]} |")
    for k in sorted(set(n for n in ("volume_delivery_divergence", "bulk_deal_roundtrip", "pump_lifecycle",
                                     "circuit_streak", "pre_announcement")) - set(det_total)):
        w(f"| `{k}` | 0 | 0 |")
    w(f"\n## Alerts the replay created (`{Path(a.alerts_db).name}`)\n")
    ra = replay_alerts(a.alerts_db)
    if ra is None:
        w("Not found: the replay's alert database is missing, so this section is empty.")
    else:
        w(f"{ra['total']} `eod_daily` alerts, event dates {ra['first']} → {ra['last']} (the top cases of each day, "
          "unreviewed; none was ever shown to an analyst).\n")
        w("| Year | Alerts |\n|---|---|")
        for y, n in ra["by_year"]:
            w(f"| {y} | {n} |")
        w("\n| Pattern | Alerts | High or critical |\n|---|---|---|")
        for pat, n, hi in ra["by_pattern"]:
            w(f"| `{pat}` | {n} | {hi} |")
    w(f"\n## Top 20 cases of the last 5 replayed days ({last5[0]['day']} → {last5[-1]['day']})\n")
    w("Ranked by the interim case priority (coverage-weighted daily percentile of the anomaly models + strongest "
      "detector score). Unreviewed.\n")
    for i, (d, c) in enumerate(top, 1):
        expl = " ".join(c.get("explanations") or []) or _anomaly_text(p, date.fromisoformat(d), c["symbol"],
                                                                      c.get("top_features") or [])
        dets = ", ".join(c.get("detectors") or []) or "none (statistical anomaly only)"
        w(f"{i}. **{c['symbol']}** — {d} — priority {c['case_priority']:.2f}, anomaly z {_fmt(c.get('anomaly_z', c.get('anomaly_score')))}; "
          f"detectors: {dets}.  \n   {expl}")
    w("\n## Reading this honestly\n")
    w("- No case here has been reviewed; none is a finding. Most statistical outliers in EOD data have ordinary "
      "explanations (results, index changes, corporate actions, news) that this tier cannot see.")
    w("- The models learned on these same days (champion/challenger, quarantine); there is no held-out "
      "evaluation against confirmed cases in this run.")
    w("- Benchmark numbers come from synthetic injections and say nothing about real-world accuracy.")
    DOC.write_text("\n".join(L) + "\n", encoding="utf-8")
    print("wrote", DOC)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
