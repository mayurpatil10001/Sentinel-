# Real-data run: public NSE data, 2024-01-01 → latest trading day

> Generated 2026-12-05 13:23 IST by `tools/real_data_report.py` from the stored replay; no number typed by hand.

> **These are unreviewed anomalies, not confirmed manipulation.** Every case below is a statistical outlier or a pattern in public end-of-day data that an analyst has not looked at. Public data can show patterns consistent with manipulation; it cannot show who traded or why. Thresholds were **not** changed after seeing these results; they are the registry / `config/daily_loop.yaml` values (case threshold z > 3.0, analyst budget 20).

## Data

| Source | Days stored | Days failed the gate | First | Last | Status |
|---|---|---|---|---|---|
| `cm_bhavcopy` | 721 | 0 | 2024-01-01 | 2026-12-04 | ok |
| `fo_bhavcopy` | 595 | 1 | 2024-07-08 | 2026-12-04 | ok |
| `delivery` | 739 | 0 | 2024-01-01 | 2026-12-04 | ok |
| `bulk_deals` | 5 | 0 | 2026-11-27 | 2026-12-04 | ok |
| `block_deals` | 5 | 0 | 2026-11-27 | 2026-12-04 | ok |
| `asm` | 6 | 0 | 2026-11-27 | 2026-12-04 | ok |
| `gsm` | 6 | 0 | 2026-11-27 | 2026-12-04 | ok |

Bulk/block deals and ASM/GSM lists start today (NSE keeps no history for them). Announcements and price-band files were not backfilled, so the pre-announcement detector had nothing to test and circuit hits use the standard-band rule. Weekdays without a CM file in years without an NSE holiday list ("possible holiday, unconfirmed"): 29 (2024-01-22, 2024-01-26, 2024-03-08, 2024-03-25, 2024-03-29, 2024-04-11, 2024-04-17, 2024-05-01, 2024-05-20, 2024-06-17, 2024-07-17, 2024-08-15 …).

Instruments per day (EQ series): median 2099, range 1779–2795.

## Daily cycle

- Days replayed in order: **721** (2024-01-01 → 2026-12-04); cycles that scored and learned: 698; data quality: ok 721.
- Decisions: **promoted** 694, **not_evaluable** 21, **rejected** 4, **no_learning** 2.
- Rejection reasons: case count > 3× median: 2; benchmark medium-strength recall@# (case list) fell # → # (t: 2.
- Cases per day (instruments with anomaly z > 3.0, or a public-data detector hit): median **89**, max **344** (the daily list shown to analysts is capped at 20; median list length 20).
- Cycle time per day (ingest excluded — files were already downloaded): median **502.2 s**, max 661.0 s, total 5889.2 min. Median per step: ingest 0.03 s, score 1.34 s, detect 4.29 s, intelligence 1.53 s, network 0.22 s, network_peak_mb 158.30 s, fingerprints 0.12 s, fingerprints_peak_mb 158.30 s, forecast 1.19 s, forecast_peak_mb 165.80 s, adapt 0.02 s, evaluate 6.73 s, promote 0.26 s, report 0.02 s.
- Synthetic injection benchmark recall@20 (champion), SYNTHETIC: median 0.50 — a regression test of the models, not real-world accuracy.

## Which public-data detectors fire

| Detector | Signals | Days with ≥ 1 signal |
|---|---|---|
| `volume_delivery_divergence` | 23846 | 698 |
| `circuit_streak` | 5399 | 692 |
| `pump_lifecycle` | 4046 | 691 |
| `bulk_deal_roundtrip` | 65 | 5 |
| `pre_announcement` | 0 | 0 |

## Top 20 cases of the last 5 replayed days (2026-11-30 → 2026-12-04)

Ranked by the interim case priority (coverage-weighted daily percentile of the anomaly models + strongest detector score). Unreviewed.

1. **GOYALALUM** — 2026-12-01 — priority 1.09, anomaly z 4.91; detectors: volume_delivery_divergence, bulk_deal_roundtrip.  
   GOYALALUM: volume 9.1σ above its usual level versus peers while delivery % is 3.0σ below (today 42.6% vs baseline 71.7%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics. GOYALALUM: 1 client(s) both bought and sold in disclosed bulk/block deals: L7 HITECH PRIVATE LIMITED (12.1% of the day's volume) bought 2,196,668 at ₹8.48 on 2026-12-01 and sold 1,566,668 at ₹8.81 on 2026-12-01 (71% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹0.03 cr/day). Trader list incomplete (2/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
2. **TPLPLASTEH** — 2026-12-02 — priority 1.08, anomaly z 4.80; detectors: volume_delivery_divergence.  
   TPLPLASTEH: volume 12.1σ above its usual level versus peers while delivery % is 2.8σ below (today 6.3% vs baseline 29.1%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
3. **ANDHRSUGAR** — 2026-12-02 — priority 1.08, anomaly z 5.01; detectors: volume_delivery_divergence, bulk_deal_roundtrip.  
   ANDHRSUGAR: volume 9.1σ above its usual level versus peers while delivery % is 4.7σ below (today 1.9% vs baseline 46.7%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics. ANDHRSUGAR: 6 client(s) both bought and sold in disclosed bulk/block deals: BLITZQUANT RESEARCH LLP (1.3% of the day's volume) bought 936,490 at ₹86.88 on 2026-12-02 and sold 936,490 at ₹86.94 on 2026-12-02 (100% matched); CLT RESEARCH TECH PRIVATE LTD (1.2% of the day's volume) bought 828,113 at ₹86.89 on 2026-12-02 and sold 828,113 at ₹86.93 on 2026-12-02 (100% matched); J4S FINANCIAL SOLUTIONS LLP (1.8% of the day's volume) bought 1,257,637 at ₹86.49 on 2026-12-02 and sold 1,257,637 at ₹86.58 on 2026-12-02 (100% matched); MARWADI SHARES AND FINANCE LTD. (1.7% of the day's volume) bought 1,176,141 at ₹86.96 on 2026-12-02 and sold 1,176,141 at ₹87.03 on 2026-12-02 (100% matched); QICAP MARKETS LLP (1.1% of the day's volume) bought 766,394 at ₹86.51 on 2026-12-02 and sold 766,394 at ₹86.57 on 2026-12-02 (100% matched); SHARE INDIA SECURITIES LIMITED (1.0% of the day's volume) bought 713,146 at ₹87.08 on 2026-12-02 and sold 713,146 at ₹87.19 on 2026-12-02 (100% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹2.63 cr/day), price moved +10.5% that day. Trader list incomplete (3/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
4. **KELLTONTEC** — 2026-11-30 — priority 1.08, anomaly z 5.39; detectors: volume_delivery_divergence.  
   KELLTONTEC: volume 6.1σ above its usual level versus peers while delivery % is 4.9σ below (today 9.5% vs baseline 46.5%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
5. **RATNAVEER** — 2026-12-01 — priority 1.08, anomaly z 2.98; detectors: bulk_deal_roundtrip.  
   RATNAVEER: 3 client(s) both bought and sold in disclosed bulk/block deals: ARIHANT CAPITAL MARKETS LIMITED (6.0% of the day's volume) bought 1,415,397 at ₹415.43 on 2026-12-01 and sold 1,415,397 at ₹424.57 on 2026-12-01 (100% matched); IMC INDIA SECURITIES PRIVATE LIMITED (2.7% of the day's volume) bought 629,748 at ₹432.87 on 2026-12-01 and sold 688,009 at ₹433.82 on 2026-12-01 (92% matched); THAKKAR NILESHKUMAR FARSHURAM HUF (1.9% of the day's volume) bought 450,050 at ₹394.11 on 2026-12-01 and sold 600,000 at ₹423.57 on 2026-11-27 (75% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: price moved +14.6% that day, on the ASM surveillance list. Trader list incomplete (2/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
6. **ANTELOPUS** — 2026-12-02 — priority 1.08, anomaly z 3.31; detectors: volume_delivery_divergence.  
   ANTELOPUS: volume 4.6σ above its usual level versus peers while delivery % is 6.6σ below (today 20.6% vs baseline 72.4%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
7. **GOYALALUM** — 2026-12-02 — priority 1.08, anomaly z 3.87; detectors: volume_delivery_divergence, bulk_deal_roundtrip.  
   GOYALALUM: volume 8.9σ above its usual level versus peers while delivery % is 4.2σ below (today 29.5% vs baseline 71.6%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics. GOYALALUM: 1 client(s) both bought and sold in disclosed bulk/block deals: VKR COMMERCIAL LLP (18.3% of the day's volume) bought 1,970,768 at ₹8.46 on 2026-12-02 and sold 1,965,246 at ₹8.71 on 2026-12-02 (100% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹0.03 cr/day), on the ASM surveillance list, one client's round trip was 18% of the day's volume. Trader list incomplete (3/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
8. **SAKSOFT** — 2026-12-04 — priority 1.07, anomaly z 6.07; detectors: volume_delivery_divergence.  
   SAKSOFT: volume 8.8σ above its usual level versus peers while delivery % is 3.8σ below (today 7.8% vs baseline 45.8%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
9. **SKMEGGPROD** — 2026-12-03 — priority 1.07, anomaly z 4.78; detectors: volume_delivery_divergence, bulk_deal_roundtrip.  
   SKMEGGPROD: volume 8.1σ above its usual level versus peers while delivery % is 5.0σ below (today 3.2% vs baseline 48.3%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics. SKMEGGPROD: 1 client(s) both bought and sold in disclosed bulk/block deals: IRAGE BROKING SERVICES LLP (1.9% of the day's volume) bought 320,219 at ₹245.76 on 2026-12-03 and sold 321,065 at ₹245.93 on 2026-12-03 (100% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹6.35 cr/day), price moved +13.7% that day. Trader list incomplete (4/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
10. **NECCLTD** — 2026-12-04 — priority 1.07, anomaly z 2.94; detectors: bulk_deal_roundtrip.  
   NECCLTD: 1 client(s) both bought and sold in disclosed bulk/block deals: RATHOD MANOJ CHHAGANLAL HUF (19.6% of the day's volume) bought 983,970 at ₹28.51 on 2026-12-04 and sold 977,855 at ₹28.52 on 2026-12-04 (99% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹0.27 cr/day), one client's round trip was 20% of the day's volume. Trader list incomplete (5/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
11. **REDTAPE** — 2026-12-02 — priority 1.07, anomaly z 5.10; detectors: volume_delivery_divergence.  
   REDTAPE: volume 7.3σ above its usual level versus peers while delivery % is 5.0σ below (today 3.9% vs baseline 49.4%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
12. **IVALUE** — 2026-12-04 — priority 1.07, anomaly z 4.02; detectors: volume_delivery_divergence, bulk_deal_roundtrip.  
   IVALUE: volume 3.9σ above its usual level versus peers while delivery % is 3.1σ below (today 8.2% vs baseline 44.1%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics. IVALUE: 1 client(s) both bought and sold in disclosed bulk/block deals: DIPAN MEHTA COMMODITIES PRIVATE LIMITED (2.2% of the day's volume) bought 456,918 at ₹259.38 on 2026-12-04 and sold 455,918 at ₹259.48 on 2026-12-04 (100% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹5.04 cr/day). Trader list incomplete (5/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
13. **GOYALALUM** — 2026-12-03 — priority 1.07, anomaly z 5.42; detectors: volume_delivery_divergence, bulk_deal_roundtrip.  
   GOYALALUM: volume 7.8σ above its usual level versus peers while delivery % is 2.6σ below (today 48.7% vs baseline 71.5%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics. GOYALALUM: 1 client(s) both bought and sold in disclosed bulk/block deals: VKR COMMERCIAL LLP (17.5% of the day's volume) bought 1,186,920 at ₹8.21 on 2026-12-03 and sold 1,015,397 at ₹8.37 on 2026-12-03 (86% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹0.03 cr/day), on the ASM surveillance list, one client's round trip was 18% of the day's volume. Trader list incomplete (4/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
14. **DENTA** — 2026-12-01 — priority 1.07, anomaly z 3.58; detectors: volume_delivery_divergence, bulk_deal_roundtrip.  
   DENTA: volume 3.0σ above its usual level versus peers while delivery % is 4.1σ below (today 5.5% vs baseline 44.4%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics. DENTA: 1 client(s) both bought and sold in disclosed bulk/block deals: J4S FINANCIAL SOLUTIONS LLP (4.5% of the day's volume) bought 180,873 at ₹250.42 on 2026-12-01 and sold 180,873 at ₹250.77 on 2026-12-01 (100% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹2.98 cr/day), price moved +12.2% that day. Trader list incomplete (2/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
15. **NECCLTD** — 2026-12-01 — priority 1.07, anomaly z 2.40; detectors: bulk_deal_roundtrip.  
   NECCLTD: 1 client(s) both bought and sold in disclosed bulk/block deals: RATHOD MANOJ CHHAGANLAL HUF (24.6% of the day's volume) bought 741,565 at ₹27.41 on 2026-12-01 and sold 751,093 at ₹27.43 on 2026-12-01 (99% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹0.25 cr/day), on the ASM surveillance list, one client's round trip was 25% of the day's volume. Trader list incomplete (2/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
16. **KITEX** — 2026-12-03 — priority 1.06, anomaly z 5.90; detectors: volume_delivery_divergence.  
   KITEX: volume 7.1σ above its usual level versus peers while delivery % is 4.1σ below (today 6.2% vs baseline 42.9%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
17. **INDIGOPNTS** — 2026-12-04 — priority 1.06, anomaly z 4.47; detectors: volume_delivery_divergence.  
   INDIGOPNTS: volume 6.7σ above its usual level versus peers while delivery % is 5.2σ below (today 5.5% vs baseline 48.9%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
18. **KITEX** — 2026-12-01 — priority 1.06, anomaly z 3.81; detectors: volume_delivery_divergence, bulk_deal_roundtrip.  
   KITEX: volume 6.4σ above its usual level versus peers while delivery % is 4.1σ below (today 5.3% vs baseline 43.0%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics. KITEX: 1 client(s) both bought and sold in disclosed bulk/block deals: CLT RESEARCH TECH PRIVATE LTD (2.3% of the day's volume) bought 1,130,948 at ₹160.86 on 2026-12-01 and sold 1,130,516 at ₹160.93 on 2026-12-01 (100% matched). A disclosed round trip can create volume without a change of ownership. Extra evidence: illiquid stock (median turnover ₹6.19 cr/day). Trader list incomplete (2/20 days). Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
19. **HMAAGRO** — 2026-11-30 — priority 1.06, anomaly z 3.64; detectors: volume_delivery_divergence.  
   HMAAGRO: volume 7.7σ above its usual level versus peers while delivery % is 4.3σ below (today 2.8% vs baseline 58.6%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.
20. **TANAA** — 2026-11-30 — priority 1.06, anomaly z 4.71; detectors: volume_delivery_divergence.  
   TANAA: volume 12.3σ above its usual level versus peers while delivery % is 3.4σ below (today 46.9% vs baseline 75.0%). Much of the volume did not end in delivery. Public end-of-day data (T1): a pattern consistent with manipulation, not proof. Thresholds are unvalidated heuristics.

## Reading this honestly

- No case here has been reviewed; none is a finding. Most statistical outliers in EOD data have ordinary explanations (results, index changes, corporate actions, news) that this tier cannot see.
- The models learned on these same days (champion/challenger, quarantine); there is no held-out evaluation against confirmed cases in this run.
- Benchmark numbers come from synthetic injections and say nothing about real-world accuracy.

## Appendix: J/K/L (network, fingerprints, forecast)

>  Generated by `tools/jkl_report.py`; no number typed by hand.

| | |
|---|---|
| Disclosed names → entities | 230 → 228 (12 everyday traders) |
| Days of disclosures | 5 |
| Clusters | 2 |
| SEBI orders by status | none |
| SEBI orders with a decision | 0 |
| Cases in the fingerprint library, with price data | 0, 0 |
| Forecast days | 719 (2024-01-01 to 2026-12-04) |
| Stocks with a forecast on the last day | 2,421 of 2,787 traded (funds are left out) |
| Forecast state | Rule-based risk index — model not yet trained (0/30 resolved) |
