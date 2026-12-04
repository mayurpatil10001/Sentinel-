# Real-data run: public NSE data, 2024-01-01 → latest trading day — **partial: 2024-01-01 to ~2024-12-15**

> **PARTIAL: 2024-01-01 TO ~2024-12-15.** The replay stopped after 236 trading days (low memory on the laptop); every number below covers only those days. The full report replaces this file once the replay is resumed and finished. These days were replayed **before** the F&O gate fix of 2026-11-29, so F&O features (OI change, basis) only exist from 2024-10-07 in them; the Data table below already shows the re-checked gate.

> **Observations on this partial run (written by Claude from the numbers below, not computed):** (1) the top cases have anomaly z of 70–160, driven by OI change and futures basis — features that were absent (0 for every instrument) until F&O data started, so their learned spread was near zero; this looks like a model artifact of a feature appearing, not 70σ market events. (2) The synthetic benchmark recall@20 has median 0.00: injected instruments can't reach a top 20 dominated by those artifacts. Neither was tuned away; both need a decision.

> Generated 2026-11-29 05:36 IST by `tools/real_data_report.py` from the stored replay; no number typed by hand.

> **These are unreviewed anomalies, not confirmed manipulation.** Every case below is a statistical outlier or a pattern in public end-of-day data that an analyst has not looked at. Public data can show patterns consistent with manipulation; it cannot show who traded or why. Thresholds were **not** changed after seeing these results; they are the registry / `config/daily_loop.yaml` values (case threshold z > 3.0, analyst budget 20).

## Data

| Source | Days stored | Days failed the gate | First | Last | Status |
|---|---|---|---|---|---|
| `cm_bhavcopy` | 716 | 0 | 2024-01-01 | 2026-11-27 | ok |
| `fo_bhavcopy` | 590 | 1 | 2024-07-08 | 2026-11-27 | ok |
| `delivery` | 734 | 0 | 2024-01-01 | 2026-11-27 | ok |
| `bulk_deals` | 1 | 0 | 2026-11-27 | 2026-11-27 | ok |
| `block_deals` | 1 | 0 | 2026-11-27 | 2026-11-27 | ok |
| `asm` | 1 | 0 | 2026-11-27 | 2026-11-27 | ok |
| `gsm` | 1 | 0 | 2026-11-27 | 2026-11-27 | ok |

Bulk/block deals and ASM/GSM lists start today (NSE keeps no history for them). Announcements and price-band files were not backfilled, so the pre-announcement detector had nothing to test and circuit hits use the standard-band rule. Weekdays without a CM file in years without an NSE holiday list ("possible holiday, unconfirmed"): 29 (2024-01-22, 2024-01-26, 2024-03-08, 2024-03-25, 2024-03-29, 2024-04-11, 2024-04-17, 2024-05-01, 2024-05-20, 2024-06-17, 2024-07-17, 2024-08-15 …).

Instruments per day (EQ series): median 1886, range 1779–1977.

## Daily cycle

- Days replayed in order: **236** (2024-01-01 → 2024-12-16); cycles that scored and learned: 236; data quality: ok 236.
- Decisions: **promoted** 224, **rejected** 12.
- Rejection reasons: case count > 3× median: 12.
- Cases per day (instruments with anomaly z > 3.0, or a public-data detector hit): median **57**, max **347** (the daily list shown to analysts is capped at 20; median list length 20).
- Cycle time per day (ingest excluded — files were already downloaded): median **8.1 s**, max 11.7 s, total 30.8 min. Median per step: ingest 0.03 s, score 1.22 s, adapt 4.67 s, evaluate 1.87 s, promote 0.24 s, report 0.03 s.
- Synthetic injection benchmark recall@20 (champion), SYNTHETIC: median 0.00 — a regression test of the models, not real-world accuracy.

## Which public-data detectors fire

| Detector | Signals | Days with ≥ 1 signal |
|---|---|---|
| `volume_delivery_divergence` | 7895 | 226 |
| `circuit_streak` | 4185 | 233 |
| `pump_lifecycle` | 217 | 134 |
| `bulk_deal_roundtrip` | 0 | 0 |
| `pre_announcement` | 0 | 0 |

## Top 20 cases of the last 5 replayed days (2024-12-10 → 2024-12-16)

Ranked by the interim case priority (anomaly z + 2 × strongest detector score). Unreviewed.

1. **JKCEMENT** — 2024-12-11 — priority 159.34, anomaly z 159.34; detectors: none (statistical anomaly only).  
   OI change 0.2232 vs baseline -0.01791 (11.6σ vs peers); futures basis 0.002723 vs baseline 0.00266 (0.1σ vs peers); delivery 13.3% vs baseline 47.7% (-2.5σ vs peers)
2. **COROMANDEL** — 2024-12-16 — priority 154.10, anomaly z 154.10; detectors: none (statistical anomaly only).  
   OI change 0.1526 vs baseline 0.003529 (10.2σ vs peers); futures basis 0.003545 vs baseline 0.003125 (0.6σ vs peers); return +2.3% (baseline +0.01%, 1.5σ vs peers)
3. **SYNGENE** — 2024-12-11 — priority 124.39, anomaly z 124.39; detectors: none (statistical anomaly only).  
   OI change -0.1424 vs baseline -0.009671 (-7.9σ vs peers); futures basis 0.004642 vs baseline 0.002827 (0.8σ vs peers); intraday range 0.04526 vs baseline 0.02357 (2.5σ vs peers)
4. **INFY** — 2024-12-16 — priority 107.49, anomaly z 107.49; detectors: none (statistical anomaly only).  
   futures basis 0.002828 vs baseline -0.005844 (6.0σ vs peers); OI change -0.02781 vs baseline -0.002812 (-1.1σ vs peers); volume 0.5× its baseline (-0.8σ vs peers)
5. **CANFINHOME** — 2024-12-10 — priority 104.43, anomaly z 104.43; detectors: none (statistical anomaly only).  
   OI change -0.1496 vs baseline 0.01103 (-6.1σ vs peers); futures basis 0.003664 vs baseline -0.008088 (1.6σ vs peers); return +1.8% (baseline -0.12%, 1.0σ vs peers)
6. **INFY** — 2024-12-12 — priority 102.39, anomaly z 102.39; detectors: none (statistical anomaly only).  
   futures basis 0.002516 vs baseline -0.005845 (5.7σ vs peers); OI change -0.04407 vs baseline -0.002286 (-1.7σ vs peers); delivery 51.0% vs baseline 60.9% (-0.6σ vs peers)
7. **INFY** — 2024-12-11 — priority 92.71, anomaly z 92.71; detectors: none (statistical anomaly only).  
   futures basis 0.002128 vs baseline -0.005846 (5.2σ vs peers); OI change -0.002648 vs baseline -0.002273 (-0.2σ vs peers); return +1.3% (baseline +0.33%, 0.7σ vs peers)
8. **NATIONALUM** — 2024-12-12 — priority 92.47, anomaly z 92.47; detectors: none (statistical anomaly only).  
   OI change 0.2255 vs baseline -0.01678 (5.1σ vs peers); futures basis 0.004593 vs baseline 0.003694 (0.2σ vs peers); return -7.5% (baseline +0.02%, -2.7σ vs peers)
9. **INFY** — 2024-12-10 — priority 91.90, anomaly z 91.90; detectors: none (statistical anomaly only).  
   futures basis 0.002361 vs baseline -0.005847 (5.3σ vs peers); OI change -0.001586 vs baseline -0.002298 (-0.2σ vs peers); volume 1.0× its baseline (-0.2σ vs peers)
10. **UNITDSPR** — 2024-12-16 — priority 87.26, anomaly z 87.26; detectors: none (statistical anomaly only).  
   OI change 0.04123 vs baseline -0.002817 (4.5σ vs peers); futures basis 0.007208 vs baseline 0.003205 (1.2σ vs peers); intraday range 0.05065 vs baseline 0.01969 (4.8σ vs peers)
11. **INFY** — 2024-12-13 — priority 87.25, anomaly z 87.25; detectors: none (statistical anomaly only).  
   futures basis 0.001175 vs baseline -0.005845 (4.6σ vs peers); OI change -0.001425 vs baseline -0.002838 (-0.2σ vs peers); delivery 50.9% vs baseline 60.6% (-0.6σ vs peers)
12. **GLENMARK** — 2024-12-13 — priority 87.11, anomaly z 87.11; detectors: none (statistical anomaly only).  
   OI change -0.1975 vs baseline -0.03374 (-4.2σ vs peers); futures basis 0.0006258 vs baseline 0.00388 (-1.4σ vs peers); intraday range 0.06419 vs baseline 0.02173 (5.2σ vs peers)
13. **GLENMARK** — 2024-12-10 — priority 84.19, anomaly z 84.19; detectors: none (statistical anomaly only).  
   OI change 0.1785 vs baseline -0.03384 (4.5σ vs peers); futures basis 0.004408 vs baseline 0.003909 (0.6σ vs peers); intraday range 0.03598 vs baseline 0.02192 (1.9σ vs peers)
14. **NAUKRI** — 2024-12-16 — priority 80.99, anomaly z 80.99; detectors: none (statistical anomaly only).  
   futures basis 0.001056 vs baseline 0.004749 (-3.4σ vs peers); OI change -0.04984 vs baseline 0.004428 (-2.0σ vs peers); delivery 67.6% vs baseline 50.2% (1.6σ vs peers)
15. **SBICARD** — 2024-12-10 — priority 80.49, anomaly z 80.49; detectors: none (statistical anomaly only).  
   OI change 0.05219 vs baseline -0.0005125 (4.3σ vs peers); futures basis 0.004044 vs baseline 0.004767 (-0.2σ vs peers); intraday range 0.03427 vs baseline 0.01538 (3.7σ vs peers)
16. **ACC** — 2024-12-11 — priority 79.03, anomaly z 79.03; detectors: none (statistical anomaly only).  
   OI change 0.07252 vs baseline -0.01017 (4.2σ vs peers); futures basis 0.004221 vs baseline 0.003132 (0.4σ vs peers); volume 1.7× its baseline (1.3σ vs peers)
17. **HINDUNILVR** — 2024-12-13 — priority 76.21, anomaly z 76.21; detectors: none (statistical anomaly only).  
   futures basis 0.0002929 vs baseline 0.004427 (-3.8σ vs peers); OI change -0.04856 vs baseline -0.01179 (-1.0σ vs peers); return +1.9% (baseline -0.10%, 1.0σ vs peers)
18. **RBLBANK** — 2024-12-10 — priority 75.46, anomaly z 75.46; detectors: none (statistical anomaly only).  
   OI change -0.05271 vs baseline -0.01679 (-3.9σ vs peers); futures basis 0.001797 vs baseline 0.003157 (-0.4σ vs peers); return +3.9% (baseline -0.12%, 1.8σ vs peers)
19. **ASIANPAINT** — 2024-12-13 — priority 73.09, anomaly z 73.09; detectors: none (statistical anomaly only).  
   OI change -0.02826 vs baseline 0.01468 (-3.6σ vs peers); futures basis 0.001391 vs baseline 0.00242 (-0.1σ vs peers); intraday range 0.02409 vs baseline 0.01563 (1.4σ vs peers)
20. **BHARTIARTL** — 2024-12-10 — priority 73.01, anomaly z 73.01; detectors: none (statistical anomaly only).  
   OI change -0.0473 vs baseline 0.006384 (-3.9σ vs peers); futures basis 0.001299 vs baseline 0.003649 (-0.3σ vs peers); turnover 5.8× its baseline (11.6σ vs peers)

## Reading this honestly

- No case here has been reviewed; none is a finding. Most statistical outliers in EOD data have ordinary explanations (results, index changes, corporate actions, news) that this tier cannot see.
- The models learned on these same days (champion/challenger, quarantine); there is no held-out evaluation against confirmed cases in this run.
- Benchmark numbers come from synthetic injections and say nothing about real-world accuracy.

## Appendix: J/K/L (network, fingerprints, forecast)

> A one-month scratch copy (21 October to 3 December 2026), not the full replay. The decisions on SEBI orders in it are technical tests, not reviews. Generated by `tools/jkl_report.py`; no number typed by hand.

| | |
|---|---|
| Disclosed names → entities | 503 → 464 (10 everyday traders) |
| Days of disclosures | 22 |
| Clusters | 2 |
| SEBI orders by status | confirmed: 1, needs_manual: 276, new: 26, proposed: 12 |
| SEBI orders with a decision | 1 |
| Cases in the fingerprint library, with price data | 1, 1 |
| Forecast days | 4 (2026-11-30 to 2026-12-03) |
| Stocks with a forecast on the last day | 2,425 of 2,792 traded (funds are left out) |
| Forecast state | Rule-based risk index — model not yet trained (0/30 resolved) |
