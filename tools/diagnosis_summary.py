"""
Markdown tables from tools/benchmark_diagnosis.py output: per template and strength, recall@20/50/100 and
median rank (median over the sample days), before (mean_z fusion) vs after (coverage_percentile fusion).

    python -m tools.diagnosis_summary var/diag_v2.json
"""
import json
import statistics
import sys

from app.nirikshak_ai.benchmark import MULTI, NOT_FOR_PROMOTION, SINGLE, STRENGTHS

LABEL = {"mean_z": "old: mean of model z", "coverage_percentile": "percentile",
         "coverage_robust_z": "new: robust z + specialist + CUSUM"}
FUSIONS = ("mean_z", "coverage_percentile", "coverage_robust_z")


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def f(x, nd=2):
    return "—" if x is None else f"{x:.{nd}f}"


def table(samples, kind: str, templates) -> list[str]:
    L = ["| Template | Strength | Fusion | days | recall@20 | recall@50 | recall@100 | median rank |",
         "|---|---|---|---|---|---|---|---|"]
    for t in templates:
        for s in STRENGTHS:
            for fu in FUSIONS:
                rows = [x[fu][kind].get(t, {}).get(s) for x in samples if fu in x]
                rows = [r for r in rows if r]
                if not rows:
                    continue
                note = " ¹" if t in NOT_FOR_PROMOTION else ""
                L.append(f"| {t}{note} | {s} | {LABEL[fu]} | {len(rows)} | {f(med([r['recall@20'] for r in rows]))} | "
                         f"{f(med([r['recall@50'] for r in rows]))} | {f(med([r['recall@100'] for r in rows]))} | "
                         f"{f(med([r['median_rank'] for r in rows]), 0)} |")
    return L


def promotion(samples) -> list[str]:
    out = []
    for fu in FUSIONS:
        vals = []
        for x in samples:
            if fu not in x:
                continue
            v = [x[fu]["single"][t]["medium"]["recall@100"] for t in SINGLE
                 if t not in NOT_FOR_PROMOTION and "medium" in x[fu]["single"].get(t, {})]
            if v:
                vals.append(sum(v) / len(v))
        out.append(f"- Promotion metric (medium-strength recall@100, mean over pump, volume_delivery, oi_concentration, "
                   f"basis_distortion), {LABEL[fu]}: median {f(med(vals))} over {len(vals)} days.")
    return out


def main():
    d = json.load(open(sys.argv[1], encoding="utf-8"))
    S = d["samples"]
    L = [f"Sample days: {len(S)} ({S[0]['day']} → {S[-1]['day']}), {sum(x['fo_instruments'] > 0 for x in S)} with "
         f"F&O data; median {statistics.median(x['instruments'] for x in S):.0f} instruments ranked per day. "
         "Values are medians over the sample days.\n",
         "### Single-day templates\n"] + table(S, "single", SINGLE) + [
         "\n¹ Pinning: EOD approximation of intraday pinning — reported, not used for promotion.\n",
         "### Multi-day templates (injected into the 13 preceding real days, scored on the final day)\n"] + \
        table(S, "multi", MULTI) + ["", "### Promotion metric\n"] + promotion(S)
    print("\n".join(L))


if __name__ == "__main__":
    main()
