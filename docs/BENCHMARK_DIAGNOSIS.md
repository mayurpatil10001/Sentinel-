# Synthetic benchmark on real data: diagnosis (before / after fixes 1–3)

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
