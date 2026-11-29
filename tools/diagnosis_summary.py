"""
Markdown tables from tools/benchmark_diagnosis.py output: per template, strength and scoring config,
recall@20/50/100 and median rank (median over the sample days), on the case list analysts see and on the
L3 ranking; then the promotion metric per config and the winner (best case-list metric; ties → simpler).

    python -m tools.diagnosis_summary var/diag_v4.json        (winner also printed to stderr as WINNER=...)
"""
import json
import statistics
import sys

from app.nirikshak_ai.benchmark import MULTI, NOT_FOR_PROMOTION, SINGLE, STRENGTHS

LABEL = {"mean_z": "old: mean of model z", "coverage_percentile": "percentile",
         "coverage_robust_z": "Bonferroni specialist", "empirical": "empirical"}
FUSIONS = ("mean_z", "coverage_percentile", "coverage_robust_z", "empirical")   # simplest first


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def f(x, nd=2):
    return "—" if x is None else f"{x:.{nd}f}"


def _pick(r, on):
    return r.get("case") if on == "case" else r


def table(samples, kind: str, templates, on: str) -> list:
    L = ["| Template | Strength | Config | days | recall@20 | recall@50 | recall@100 | median rank |",
         "|---|---|---|---|---|---|---|---|"]
    for t in templates:
        for s in STRENGTHS:
            for fu in FUSIONS:
                rows = [x[fu][kind].get(t, {}).get(s) for x in samples if fu in x]
                rows = [_pick(r, on) for r in rows if r and _pick(r, on)]
                if not rows:
                    continue
                note = " ¹" if t in NOT_FOR_PROMOTION else ""
                L.append(f"| {t}{note} | {s} | {LABEL[fu]} | {len(rows)} | {f(med([r['recall@20'] for r in rows]))} | "
                         f"{f(med([r['recall@50'] for r in rows]))} | {f(med([r['recall@100'] for r in rows]))} | "
                         f"{f(med([r['median_rank'] for r in rows]), 0)} |")
    return L


def promotion(samples, on: str):
    out, best = [], {}
    for fu in FUSIONS:
        vals = []
        for x in samples:
            if fu not in x:
                continue
            v = [_pick(x[fu]["single"][t]["medium"], on)["recall@100"] for t in SINGLE
                 if t not in NOT_FOR_PROMOTION and "medium" in x[fu]["single"].get(t, {})]
            if v:
                vals.append(sum(v) / len(v))
        best[fu] = med(vals)
        where = "case list" if on == "case" else "L3 ranking"
        out.append(f"- {LABEL[fu]} (`{fu}`): medium recall@100 on the {where}, mean over pump, volume_delivery, "
                   f"oi_concentration, basis_distortion: median **{f(med(vals))}** over {len(vals)} days.")
    return out, best


def main():
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    S = d["samples"]
    L = [f"Sample days: {len(S)} ({S[0]['day']} → {S[-1]['day']}), {sum(x['fo_instruments'] > 0 for x in S)} with "
         f"F&O data; median {statistics.median(x['instruments'] for x in S):.0f} instruments per day. "
         "Medians over the sample days.\n"]
    L += ["### Single-day templates — on the case list analysts see\n"] + table(S, "single", SINGLE, "case")
    L += ["", "### Single-day templates — on the L3 ranking\n"] + table(S, "single", SINGLE, "l3")
    L += ["", "¹ Pinning: EOD approximation of intraday pinning — reported, not used for promotion.", ""]
    L += ["### Multi-day templates — on the case list (injected into the 13 preceding real days, final day)\n"]
    L += table(S, "multi", MULTI, "case")
    L += ["", "### Multi-day templates — on the L3 ranking\n"] + table(S, "multi", MULTI, "l3")
    case_lines, best = promotion(S, "case")
    l3_lines, _ = promotion(S, "l3")
    scored = {k: v for k, v in best.items() if v is not None}
    top = max(scored.values()) if scored else None
    winner = next((fu for fu in FUSIONS if scored.get(fu) == top), None)     # ties → simpler (earlier)
    L += ["", "### Promotion metric (decides the winner)\n"] + case_lines
    L += ["", "On the L3 ranking (reported only):\n"] + l3_lines
    L += ["", f"**Winner: {LABEL.get(winner, winner)} (`{winner}`)** — best case-list promotion metric; ties go to "
              f"the simpler config (order: {', '.join(FUSIONS)})."]
    print("\n".join(L))
    print(f"WINNER={winner}", file=sys.stderr)


if __name__ == "__main__":
    main()
