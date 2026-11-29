# Synthetic benchmark on real data

## Spread-sized templates and coverage-weighted fusion (2026-11-29)

> Generated from `var/diag_v2.json` by `tools/benchmark_diagnosis.py` and `tools/diagnosis_summary.py`:
> 200 real trading days from 2024-01-01, 20 sample days after a 60-day warm-up, in memory only (no KB,
> replay output or download touched). Injections are **SYNTHETIC**. Each injected feature is moved to
> k × that feature's real cross-sectional spread that day (spread = 1.4826 · MAD of the day's real peer z):
> weak k = 3, medium 5, strong 8. Two models are stepped side by side, identical except the L3 fusion:
> **before** = plain mean of the model z's, **after** = each model's daily percentile rank, weighted by the
> share of the instrument's observed features the model can see. Detector thresholds were not touched.

Sample days: 20 (2024-04-01 → 2024-10-15), 10 with F&O data; median 1890 instruments ranked per day. Values are medians over the sample days.

### Single-day templates

| Template | Strength | Fusion | days | recall@20 | recall@50 | recall@100 | median rank |
|---|---|---|---|---|---|---|---|
| pump | weak | before (mean of model z) | 20 | 0.00 | 0.00 | 0.60 | 93 |
| pump | weak | after (coverage-weighted percentile) | 20 | 0.00 | 0.30 | 0.85 | 62 |
| pump | medium | before (mean of model z) | 20 | 0.40 | 0.90 | 1.00 | 24 |
| pump | medium | after (coverage-weighted percentile) | 20 | 0.65 | 0.90 | 1.00 | 11 |
| pump | strong | before (mean of model z) | 20 | 1.00 | 1.00 | 1.00 | 8 |
| pump | strong | after (coverage-weighted percentile) | 20 | 0.80 | 1.00 | 1.00 | 6 |
| volume_delivery | weak | before (mean of model z) | 20 | 0.00 | 0.00 | 0.20 | 131 |
| volume_delivery | weak | after (coverage-weighted percentile) | 20 | 0.00 | 0.15 | 0.50 | 101 |
| volume_delivery | medium | before (mean of model z) | 20 | 0.00 | 0.60 | 1.00 | 46 |
| volume_delivery | medium | after (coverage-weighted percentile) | 20 | 0.20 | 0.45 | 0.80 | 57 |
| volume_delivery | strong | before (mean of model z) | 20 | 0.65 | 1.00 | 1.00 | 17 |
| volume_delivery | strong | after (coverage-weighted percentile) | 20 | 0.35 | 0.60 | 0.85 | 42 |
| oi_concentration | weak | before (mean of model z) | 10 | 0.00 | 0.00 | 0.00 | 1160 |
| oi_concentration | weak | after (coverage-weighted percentile) | 10 | 0.00 | 0.00 | 0.00 | 1339 |
| oi_concentration | medium | before (mean of model z) | 10 | 0.00 | 0.00 | 0.00 | 1156 |
| oi_concentration | medium | after (coverage-weighted percentile) | 10 | 0.00 | 0.00 | 0.00 | 1234 |
| oi_concentration | strong | before (mean of model z) | 10 | 0.00 | 0.00 | 0.00 | 1097 |
| oi_concentration | strong | after (coverage-weighted percentile) | 10 | 0.00 | 0.00 | 0.00 | 1011 |
| basis_distortion | weak | before (mean of model z) | 10 | 0.00 | 0.00 | 0.00 | 1173 |
| basis_distortion | weak | after (coverage-weighted percentile) | 10 | 0.00 | 0.00 | 0.00 | 1110 |
| basis_distortion | medium | before (mean of model z) | 10 | 0.00 | 0.00 | 0.00 | 867 |
| basis_distortion | medium | after (coverage-weighted percentile) | 10 | 0.00 | 0.00 | 0.00 | 886 |
| basis_distortion | strong | before (mean of model z) | 10 | 0.00 | 0.00 | 0.00 | 488 |
| basis_distortion | strong | after (coverage-weighted percentile) | 10 | 0.00 | 0.00 | 0.00 | 737 |
| pinning ¹ | weak | before (mean of model z) | 20 | 0.00 | 0.05 | 0.50 | 96 |
| pinning ¹ | weak | after (coverage-weighted percentile) | 20 | 0.00 | 0.30 | 0.60 | 82 |
| pinning ¹ | medium | before (mean of model z) | 20 | 0.20 | 0.85 | 1.00 | 34 |
| pinning ¹ | medium | after (coverage-weighted percentile) | 20 | 0.25 | 0.50 | 0.80 | 54 |
| pinning ¹ | strong | before (mean of model z) | 20 | 1.00 | 1.00 | 1.00 | 8 |
| pinning ¹ | strong | after (coverage-weighted percentile) | 20 | 0.30 | 0.60 | 0.90 | 40 |

¹ Pinning: EOD approximation of intraday pinning — reported, not used for promotion.

### Multi-day templates (injected into the 13 preceding real days, scored on the final day)

| Template | Strength | Fusion | days | recall@20 | recall@50 | recall@100 | median rank |
|---|---|---|---|---|---|---|---|
| pump_multiday | weak | before (mean of model z) | 20 | 0.00 | 0.00 | 0.10 | 153 |
| pump_multiday | weak | after (coverage-weighted percentile) | 20 | 0.00 | 0.11 | 0.42 | 112 |
| pump_multiday | medium | before (mean of model z) | 20 | 0.00 | 0.60 | 1.00 | 48 |
| pump_multiday | medium | after (coverage-weighted percentile) | 20 | 0.30 | 0.60 | 0.90 | 46 |
| pump_multiday | strong | before (mean of model z) | 20 | 1.00 | 1.00 | 1.00 | 12 |
| pump_multiday | strong | after (coverage-weighted percentile) | 20 | 0.50 | 0.70 | 1.00 | 24 |
| vdd_multiday | weak | before (mean of model z) | 20 | 0.00 | 0.00 | 0.15 | 132 |
| vdd_multiday | weak | after (coverage-weighted percentile) | 20 | 0.00 | 0.10 | 0.40 | 111 |
| vdd_multiday | medium | before (mean of model z) | 20 | 0.00 | 0.45 | 1.00 | 54 |
| vdd_multiday | medium | after (coverage-weighted percentile) | 20 | 0.10 | 0.40 | 0.70 | 61 |
| vdd_multiday | strong | before (mean of model z) | 20 | 0.50 | 1.00 | 1.00 | 19 |
| vdd_multiday | strong | after (coverage-weighted percentile) | 20 | 0.30 | 0.55 | 0.80 | 42 |

### Promotion metric

- Promotion metric (medium-strength recall@100, mean over pump, volume_delivery, oi_concentration, basis_distortion), before (mean of model z): median 0.59 over 20 days.
- Promotion metric (medium-strength recall@100, mean over pump, volume_delivery, oi_concentration, basis_distortion), after (coverage-weighted percentile): median 0.47 over 20 days.


### What the numbers say (written by Claude from the tables; not tuned)

- **Weak (3σ) is poor, as expected** (recall@20 = 0.00 for every template under both fusions).
- **Medium and strong single-day pump / volume–delivery are found** (recall@100 0.80–1.00); multi-day
  templates behave like their single-day counterparts at the same final-day strength — the final day carries
  the signal; the 1.5–3σ build-up days don't add detectable persistence in this L3 (it scores one day at a time).
- **OI concentration and basis distortion are not found at any strength, with either fusion** (recall@100 = 0,
  median rank ~500–1,300 of ~1,890). Checked on 2024-09-13: the injection is correct (basis peer z moves
  exactly to 8 × 0.62 = 4.9), but (a) the real spread of these features is narrow (σ ≈ 0.6), so "8σ" is only z ≈ 5;
  (b) Mahalanobis treats it as one deviation among 7 features (D² ≈ 16–34 with 7 degrees of freedom → z ≈ 2–4);
  (c) Half-Space Trees cannot see F&O features and scores these instruments as ordinary (z −2 … +0.8). The
  combined anomaly z of the injected instruments was 0.3–2.3 vs a real 99th percentile of 4.3. A one-feature
  F&O move is diluted in a 7-feature joint score, by either fusion.
- **The coverage-weighted percentile fusion ranks injected cases lower than the old mean of z's** on most
  templates at medium/strong (e.g. volume–delivery medium recall@100 1.00 → 0.80, strong pinning median rank
  8 → 40; promotion metric median 0.59 → 0.47). Likely cause: percentiles cap every model at "rank 1" — an
  extreme deviation in one model and a top-1 % in the other average to less than a real instrument that is
  merely high in both; the old z mean kept the size of the deviation. It does help weak injections slightly
  (pump weak recall@100 0.60 → 0.85).
- Neither the fusion choice nor the F&O dilution was changed — both are decisions. Pinning (EOD approximation)
  is reported, not used for promotion.

---

## Earlier diagnosis (fixed-multiplier templates, before / after fixes 1–3)

> Generated from `var/diag_before.json` / `var/diag_after.json` by `tools/benchmark_diagnosis.py` (200 real
> trading days from 2024-01-01; 20 sample days after a 60-day warm-up) and `tools/diagnosis_summary.py`.
> In memory only: no KB, replay output or download was touched. Injections are **SYNTHETIC**; the
> templates were **not changed**. Fixes 1–3 = missing is NaN and masked (not 0), per-feature warm-up
> (20 observations), cross-sectional scale floor + z cap at 10.

### Before fixes 1–3 — 20 sample days 2024-04-01 → 2024-10-15 (10 with F&O data)

Median over the sample days. Recall = share of the 10 injected instruments ranked in the top K.

| Template | recall@20 | recall@50 | recall@100 | median rank | — without OI/basis: recall@20 | recall@100 | median rank |
|---|---|---|---|---|---|---|---|
| pump (n=20) | 0.00 | 0.00 | 0.10 | 205 | 0.10 | 0.40 | 129 |
| volume_delivery (n=20) | 0.00 | 0.00 | 0.00 | 304 | 0.00 | 0.20 | 210 |
| oi_concentration (n=1) | 0.00 | 0.00 | 0.00 | 1436 | — | — | — |
| pinning (n=20) | 0.00 | 0.00 | 0.00 | 526 | 0.00 | 0.00 | 464 |
| basis_distortion (n=1) | 0.00 | 0.00 | 0.00 | 1324 | — | — | — |

Instruments ranked per day: median 1890. Real top-5 anomaly scores, median of the daily maximum: 20.05; of the 5th: 10.61.

Injection size vs the feature's real spread (peer z; median over sample days):

| Template | feature | injected median z | real median abs(z) | real p99 abs(z) |
|---|---|---|---|---|
| pump | delivery_pct | 1.5 | 0.81 | 5.0 |
| pump | log_return | 3.9 | 0.47 | 4.4 |
| pump | log_turnover | 2.1 | 0.93 | 7.2 |
| pump | log_volume | 2.0 | 0.87 | 7.0 |
| volume_delivery | delivery_pct | -4.6 | 0.81 | 5.0 |
| volume_delivery | log_turnover | 1.8 | 0.93 | 7.2 |
| volume_delivery | log_volume | 1.9 | 0.86 | 7.0 |
| oi_concentration | oi_change | — | — | — |
| pinning | log_volume | 1.1 | 0.86 | 7.0 |
| pinning | range | -1.8 | 0.64 | 8.2 |
| basis_distortion | basis | — | — | — |

### After fixes 1–3 — 20 sample days 2024-04-01 → 2024-10-15 (10 with F&O data)

Median over the sample days. Recall = share of the 10 injected instruments ranked in the top K.

| Template | recall@20 | recall@50 | recall@100 | median rank | — without OI/basis: recall@20 | recall@100 | median rank |
|---|---|---|---|---|---|---|---|
| pump (n=20) | 0.10 | 0.20 | 0.40 | 109 | 0.10 | 0.45 | 106 |
| volume_delivery (n=20) | 0.00 | 0.00 | 0.10 | 239 | 0.00 | 0.10 | 232 |
| oi_concentration (n=10) | 0.00 | 0.00 | 0.00 | 572 | — | — | — |
| pinning (n=20) | 0.00 | 0.00 | 0.00 | 505 | 0.00 | 0.00 | 486 |
| basis_distortion (n=10) | 0.00 | 0.20 | 0.45 | 97 | — | — | — |

Instruments ranked per day: median 1890. Real top-5 anomaly scores, median of the daily maximum: 6.11; of the 5th: 4.98.

Injection size vs the feature's real spread (peer z; median over sample days):

| Template | feature | injected median z | real median abs(z) | real p99 abs(z) |
|---|---|---|---|---|
| pump | delivery_pct | 1.5 | 0.81 | 5.0 |
| pump | log_return | 3.5 | 0.48 | 4.5 |
| pump | log_turnover | 1.8 | 0.93 | 7.2 |
| pump | log_volume | 1.8 | 0.87 | 7.0 |
| volume_delivery | delivery_pct | -4.4 | 0.81 | 5.0 |
| volume_delivery | log_turnover | 1.5 | 0.93 | 7.2 |
| volume_delivery | log_volume | 1.7 | 0.87 | 7.0 |
| oi_concentration | oi_change | 11.1 | 0.36 | 3.3 |
| pinning | log_volume | 1.0 | 0.87 | 7.0 |
| pinning | range | -1.7 | 0.64 | 8.2 |
| basis_distortion | basis | 9.1 | 0.42 | 4.1 |


## F&O templates per sample day (after fixes)

| Day | F&O instruments | OI median rank | OI recall@100 | basis median rank | basis recall@100 |
|---|---|---|---|---|---|
| 2024-07-15 | 181 | 1157 | 0.0 | 1668 | 0.0 |
| 2024-07-25 | 181 | 1536 | 0.0 | 1346 | 0.0 |
| 2024-08-05 | 181 | 1156 | 0.0 | 1546 | 0.0 |
| 2024-08-14 | 181 | 46 | 0.6 | 83 | 0.6 |
| 2024-08-26 | 181 | 72 | 0.9 | 106 | 0.4 |
| 2024-09-04 | 180 | 562 | 0.1 | 38 | 0.8 |
| 2024-09-13 | 180 | 310 | 0.0 | 61 | 0.9 |
| 2024-09-24 | 180 | 418 | 0.0 | 28 | 0.8 |
| 2024-10-04 | 180 | 582 | 0.0 | 88 | 0.5 |
| 2024-10-15 | 179 | 812 | 0.0 | 111 | 0.4 |

F&O features start 2024-07-08. They enter L3 only after 20 observations per instrument (fix 2), so on the
first three F&O sample days the OI/basis injections can't be seen and rank ~1,000+ of ~1,890.

## Cause

1. **Before the fixes, the real cases were artifacts.** Missing F&O values were filled with 0, so the learned
   variance of OI change and basis was ~0 and the first real values gave anomaly z up to ~150 (daily maximum
   median 20.1 on the sample days, 5th-highest 10.6). Injected instruments had to beat those to enter the top K;
   with OI/basis switched off the CM templates already ranked better (pump median rank 205 → 129). F&O
   instruments were almost never "quiet", so the OI/basis templates were testable on 1 of 20 days. After the
   fixes the real daily maximum is 6.1 (5th: 5.0), both F&O templates are testable on all 10 F&O days, and
   switching OI/basis off no longer changes the CM templates (the F&O features no longer hide them).
2. **The CM templates are small compared with real day-to-day variation (main cause now).** On real data,
   volume ×5 is only ≈ 2σ against peers (injected peer z 2.0–2.1), while 1 % of real instruments exceed 7σ in
   volume on an ordinary day; the pump's +8 % return is 3.5σ, below the real 99th percentile (4.5); pinning's
   range ×0.15 is −1.7σ (real p99 8.2). With ~1,890 instruments, ~19 real ones sit above the p99 on each
   feature every day, so a top 20 is mostly real outliers and the injections rank in the low hundreds (pump
   median rank 109, volume–delivery 239, pinning 505). The templates were sized on the synthetic test market
   (Phase F), whose noise is much smaller than real stocks'.
3. **F&O injections are diluted by the score fusion.** OI and basis injections are large (peer z 11.1 and 9.1,
   capped at 10), but `anomaly_score` averages the Half-Space-Trees z — which by design sees only the CM
   features — with the Mahalanobis z, so an F&O-only deviation counts about half. Basis recovers once warmed up
   (rank ~30–110, recall@100 0.4–0.9); OI stays weaker and erratic (rank 46–812). Why OI is weaker than basis was not
   isolated here (its learned variance from real, heavier-tailed OI changes is one candidate) — not verified.

What this means: a recall@20 near 0 on real data says the injections are too small to stand out among ~1,890
real instruments, not that the models miss large anomalies. Template sizes (e.g. relative to each feature's
real spread) and the fusion rule are owner decisions; nothing was changed.
