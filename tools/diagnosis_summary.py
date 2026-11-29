"""
Summarise tools/benchmark_diagnosis.py output(s) as Markdown tables.

    python -m tools.diagnosis_summary var/diag_before.json var/diag_after.json
"""
import json
import statistics
import sys

from app.nirikshak_ai.benchmark import TEMPLATES

KS = (20, 50, 100)


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def f(x, nd=2):
    return "—" if x is None else f"{x:.{nd}f}"


def summarise(path: str, label: str) -> list[str]:
    d = json.load(open(path, encoding="utf-8"))
    S = d["samples"]
    L = [f"### {label} — {len(S)} sample days {S[0]['day']} → {S[-1]['day']} "
         f"({sum(s['fo_instruments'] > 0 for s in S)} with F&O data)\n",
         "Median over the sample days. Recall = share of the 10 injected instruments ranked in the top K.\n",
         "| Template | recall@20 | recall@50 | recall@100 | median rank | — without OI/basis: recall@20 | recall@100 | median rank |",
         "|---|---|---|---|---|---|---|---|"]
    for t in TEMPLATES:
        a = [s["with_fo"].get(t) for s in S if s["with_fo"].get(t)]
        b = [s["without_oi_basis"].get(t) for s in S if s["without_oi_basis"].get(t)]
        g = lambda rows, k: med([r[k] for r in rows])
        L.append(f"| {t} (n={len(a)}) | {f(g(a, 'recall@20'))} | {f(g(a, 'recall@50'))} | {f(g(a, 'recall@100'))} | "
                 f"{f(g(a, 'median_rank'), 0)} | {f(g(b, 'recall@20'))} | {f(g(b, 'recall@100'))} | "
                 f"{f(g(b, 'median_rank'), 0)} |")
    n_inst = med([s["instruments"] for s in S])
    L.append(f"\nInstruments ranked per day: median {n_inst:.0f}. Real top-5 anomaly scores, median of the daily "
             f"maximum: {f(med([s['real_top5_scores'][0] for s in S]))}; of the 5th: "
             f"{f(med([s['real_top5_scores'][-1] for s in S]))}.\n")
    L.append("Injection size vs the feature's real spread (peer z; median over sample days):\n")
    L.append("| Template | feature | injected median z | real median abs(z) | real p99 abs(z) |\n|---|---|---|---|---|")
    for t in TEMPLATES:
        feats = sorted({k for s in S for k in s["injection_size"].get(t, {})})
        for ft in feats:
            rows = [s["injection_size"][t][ft] for s in S if ft in s["injection_size"].get(t, {})]
            L.append(f"| {t} | {ft} | {f(med([r['injected_median_pz'] for r in rows]), 1)} | "
                     f"{f(med([r['real_median_abs_pz'] for r in rows]), 2)} | "
                     f"{f(med([r['real_p99_abs_pz'] for r in rows]), 1)} |")
    return L


def main():
    out = []
    labels = sys.argv[sys.argv.index("--labels") + 1].split(",") if "--labels" in sys.argv else ["Before fixes 1–3", "After fixes 1–3"]
    paths = [a for a in sys.argv[1:] if a.endswith(".json")]
    for path, label in zip(paths, labels):
        out += summarise(path, label) + [""]
    print("\n".join(out))


if __name__ == "__main__":
    main()
