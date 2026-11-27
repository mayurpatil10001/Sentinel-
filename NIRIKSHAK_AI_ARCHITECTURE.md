# NIRIKSHAK AI — Scalable Architecture + Laptop Edition Build Spec

> **For Claude Code.** This file extends `NIRIKSHAK_BUILD_PROMPT.md`.
> **Run order:** Phases 0 → 1 → 2 (build prompt) → **A → B → C → D → E → F** (this file) → Phases 3–7 (build prompt) → **G → H → I** (this file).
> Run one phase per message: *"Read NIRIKSHAK_AI_ARCHITECTURE.md and NIRIKSHAK_BUILD_PROMPT.md. Do Phase A only."*
> All global rules from the build prompt still apply: tests green, commit per phase, no pickle, honest UI, plan first, and stop and ask if this spec conflicts with the code.

---

## Part 1 — The design idea

**One codebase, two deployment profiles.**

| | `laptop` profile (build now) | `cluster` profile (SEBI scale, later) |
|---|---|---|
| Hardware | HP Victus class: ~16 GB RAM, 6–8 GB GPU, SSD | Data-centre cluster, GPU nodes |
| Data | Public EOD files + broker API for a watchlist | Full exchange order and trade logs, client/PAN linkage |
| Event bus | In-process queue | Kafka (or equivalent) |
| Market store | DuckDB + Parquet (partitioned by date) | Columnar warehouse + data lake (ClickHouse / Iceberg class) |
| Graph store | SQLite adjacency tables + NumPy | Distributed graph engine |
| Feature store | SQLite/Parquet with point-in-time reads | Dedicated feature store |
| Model / KB store | SQLite + JSON | Model registry + object store |
| Compute | Thread pool, one nightly job | Stream processors + batch cluster |

**Rule:** the AI code never imports an infrastructure library directly. It talks to **ports** (interfaces), and each profile provides **adapters**. Going from laptop to SEBI scale means writing new adapters and changing a config file, without rewriting the AI.

### Data tiers

| Tier | Data | Who can access | What it unlocks |
|---|---|---|---|
| **T1 Public EOD** | NSE CM + F&O bhavcopy (UDiFF format), security-wise delivery %, bulk/block deals, ASM/GSM surveillance lists, price-band changes, corporate announcements | Anyone, free | Pump lifecycle, volume–delivery divergence, bulk-deal round-trips, circuit streaks, pre-announcement abnormal returns, derivatives EOD |
| **T2 Broker** | Fyers 1-min candles (watchlist), option chain snapshots, quotes and top-5 depth | You (Fyers account) | Intraday anomalies, OI, pinning, basis |
| **T3 Regulator** | Every order event from every member, trades with client codes, PAN/KYC linkage | SEBI / exchanges only | Spoofing, layering, circular trading, collusion networks |

The laptop builds and tests the **T3 code path with synthetic data** (`demo/generate_synthetic_orderflow.py`), so it's ready to plug in when real access exists. Laptop T3 results must always be labelled "synthetic".

---

## Part 2 — The Nirikshak Brain (7 layers)

```
L0  Ingest + data-quality gate        (bad data never teaches the model)
L1  Normality models                  (what "normal" is — learned daily, no labels needed)
L2  Pattern detectors                 (rules: existing + new public-data detectors)
L3  Unsupervised anomaly models       (from scratch: Half-Space Trees, peer-residual Mahalanobis, optional autoencoder)
L4  Supervised learning from verdicts (build prompt Phases 3–7 + weak-label head)
L5  Fusion + ranking                  (one ranked daily case list, optimised for analyst budget)
L6  Knowledge base + self-adaptation governance (versions, champion/challenger, rollback)
```

### L0 — Ingest and quality gate
- Schema validation, row-count sanity (for example, CM bhavcopy symbol count within ±10% of its 20-day median), no duplicate keys, prices > 0, and a trading-calendar check.
- **If the gate fails, nothing learns that day.** The system still scores with yesterday's knowledge and flags "data quality: degraded" in the UI.

### L1 — Normality models (the daily self-adaptation core)
This is what lets the system adapt to daily market data **without needing labels**. For each instrument, it learns what normal looks like and keeps updating that.
- **Robust baselines** per instrument: EWMA mean/variance of log-return, log-volume, delivery %, turnover, intraday range, OI change, and futures basis. Use median/MAD-style robust updates.
- **Seasonality adjustment:** weekday, expiry week/day, results season, index rebalance days, and pre-holiday sessions. Calendar features are config-driven.
- **Peer groups:** rolling 60-day return correlation, clustered with incremental k-medoids from scratch, combined with sector. Anomalies are measured as **residuals vs peers**, so market-wide moves (budget day, global sell-off) don't flag every stock.
- **Market regime:** daily state (calm / volatile / trending / event) via online k-means on market-wide features (breadth, index return, VIX proxy, total turnover). Thresholds and anomaly cut-offs are regime-conditional.
- **Quarantine (critical):** when updating baselines, observations that today's model scored as highly anomalous get down-weighted (for example, weight = 1 / (1 + anomaly_z²)). Without this, a slow pump gradually becomes "normal" and the system goes blind to it.

### L2 — Pattern detectors
Keep the existing detectors, reading thresholds through the resolver from build-prompt Phase 6. Add these T1 detectors (each in `app/detection/`, with tests, thresholds in the registry as `UNVALIDATED_HEURISTIC`):
1. **Volume–delivery divergence:** volume far above baseline while delivery % is far below baseline. This is a public proxy for wash/circular trading.
2. **Bulk-deal round-trip:** the same client name buys and sells the same scrip within N days in bulk/block deals.
3. **Pump lifecycle state machine** (illiquid / small-cap): `dormant → accumulation → markup → distribution → collapse`, driven by peer-residual return, volume, delivery %, circuit hits and price-band changes. The alert fires on entering `markup` (early), with the current state and day count in the explanation.
4. **Circuit-hit streaks:** repeated upper circuits in low-float or illiquid scrips, compared against peers.
5. **Pre-announcement abnormal returns:** reuse `app/harm_estimation/event_study.py`. Abnormal return or volume in the N days before a price-sensitive corporate announcement is a public proxy for insider trading.
6. **Existing derivatives detectors** (OI, pinning, basis) now use L1 baselines instead of fixed numbers where possible.

### L3 — Unsupervised anomaly models (from scratch)
- **Streaming Half-Space Trees** (NumPy): an online isolation-forest-style detector that updates every day. Inputs: the L1 residual features.
- **Peer-residual robust Mahalanobis:** a shrinkage covariance per peer group, updated daily.
- **Optional deep autoencoder** in `app/nirikshak_ai/deep/`, behind the flag `ENABLE_DEEP=false`. This is the **only** place PyTorch is allowed. It trains from random initialisation on local data only (no pretrained weights) and uses the GPU if available. It learns sequences of 20-day feature windows, and reconstruction error is the anomaly score.
- Output: `anomaly_score` with per-feature attribution (which features deviate most).

### L4 — Supervised learning
- Build-prompt Phases 3–7 (verdicts, case memory, online ensemble, adaptive thresholds, KB).
- **Plus a weak-label head:** a separate learner trained on public signals: ASM/GSM list inclusion, exchange price-band cuts, and SEBI interim orders naming the scrip. Default weights are low (0.2–0.5).
  - **This head is kept separate** from the verdict head, so the AI doesn't just learn to copy the exchange's own surveillance.
  - The fusion layer shows both heads separately.
  - Weak labels **never** count toward the 30-verdict activation rule.

### L5 — Fusion and ranking
- Combine detector evidence, anomaly score, the verdict-head probability (if active) and the weak-label head into one `case_priority`.
- Start with a transparent weighted formula. Once verdicts exist, learn the weights online to maximise **precision@K**, where K = the daily analyst review budget (setting, default 20).
- Output: a **Daily Case List**. Each case has an evidence bundle: which layers fired, by how much compared to normal, similar past cases, and the pump lifecycle state if relevant.

### L6 — Governance of self-adaptation

**Allowed to change automatically:**
- L1 baselines, peer groups and regime model.
- L3 model parameters.
- L4 learner weights and ensemble weights.
- L5 fusion weights.
- Feature selection from a predefined feature library (Phase H).
- New *candidate* pattern clusters (Phase H, shown to analysts).

**Requires human approval:**
- Threshold changes (`suggest` mode default).
- Promoting an emerging pattern to a named pattern_type.
- Enabling the deep model.

**Never allowed:**
- Changing its own code.
- Changing hard bounds.
- Deleting history.
- Using its own outputs as training labels.
- Any external action (it never files or sends anything to SEBI automatically).

**Champion/challenger:** see the Phase F daily loop.

---

## Part 3 — The daily self-adaptation loop (laptop)

Runs automatically after NSE publishes EOD files (evening). It polls until files exist, with a give-up time configurable (default 23:00 IST). It can also be run manually from the desktop app.

```
1. INGEST     T1 files + T2 day data → L0 quality gate
2. SCORE      score today with CHAMPION (yesterday's KB) → Daily Case List
              (score BEFORE learning, so today's anomalies aren't absorbed into "normal" first)
3. ADAPT      build CHALLENGER: champion + today's L1/L3 updates (with quarantine) + new verdicts
4. EVALUATE   challenger vs champion on:
              a) Synthetic injection benchmark (below): recall at K
              b) Prequential verdict metrics (if ≥30 verdicts)
              c) Alert-volume stability: today's case count within 3× of its 20-day median
              d) Normal-day false-alert rate on the 10 most recent quiet days
5. PROMOTE    if challenger is not worse beyond tolerance on any check → promote, write KB version
              else keep champion, write "challenger_rejected" with the reasons
6. REPORT     drift report + Daily Briefing for the desktop app's next open
```

**Synthetic injection benchmark** (`app/nirikshak_ai/benchmark.py`):
- Each day, take real data for a random sample of 50 quiet instruments and inject known manipulation templates into copies: pump lifecycle, volume–delivery divergence, OI concentration, pinning, basis distortion. Use fixed seeds stored in the KB version.
- Measure recall@K and score separation.
- This gives a daily, label-free regression test. It doesn't prove real-world accuracy; the UI and README must say so.

**Performance budget:** the whole nightly loop must finish in **< 15 minutes** on the laptop profile with a 2-year backfill and about 2,500 symbols. Log the timing of each step. Rough data sizes: T1 is about 100 MB/year in Parquet; T2 1-min data for 200 symbols is a few hundred MB/year.

---

## Part 4 — Cluster (SEBI-scale) reference architecture

Write this as `docs/ARCHITECTURE_CLUSTER.md` (in Phase I). It's a design document, not code.

```
Exchange order + trade logs (all members, real-time drop copy)
   │
   ▼
Event bus (partitioned by instrument) ──► Stream processors: real-time features
   │                                        (cancel ratios per client, order-to-trade ratio,
   │                                         LOB imbalance, quote stuffing rates)
   ├──► Hot store (columnar, days)          ──► Real-time scoring (spoofing/layering, seconds)
   ├──► Data lake (Parquet/Iceberg, years)  ──► Batch: EOD pump, insider, collusion models
   └──► Entity + trade graph pipeline       ──► Graph models: circular trading, account rings
          (PAN/KYC/address/phone/bank linkage → entity resolution)
   │
   ▼
Feature store (point-in-time correct) ──► Model registry ──► Same L0–L6 Brain, cluster adapters
   │
   ▼
Case management + analyst review ──► Verdicts ──► back into L4 (the same learning loop)
```

The document must cover:
- **Models at this scale:**
  - Order-book event sequence models (transformers), self-supervised on SEBI's own data and trained from scratch.
  - Temporal graph neural networks over account–trade graphs.
  - Entity resolution for linked accounts.
  - In-house text models for SMS/Telegram/social "tip" campaigns (pump amplification).
  - All with the same governance (L6).
- **Latency tiers:** real-time (seconds) for spoofing, intraday for collusion, EOD for pump/insider.
- **Privacy:** PII tokenised at ingest (reuse `app/security/pii.py` concepts), role-based access, every query audited, analysts see tokens until authorised.
- **Scaling path:** which laptop adapter maps to which cluster component, and what must change in each. Nothing in `app/nirikshak_ai/` should change.
- **Honest section:** at this scale, results depend mostly on data access, label quality and governance, not model cleverness. Don't put any numeric performance claims in this document.

---

## Part 5 — Build phases

### Phase A — Ports, adapters, profiles + bhavcopy fix
- Create `app/platform/ports.py` with these interfaces: `EventBus`, `MarketStore`, `GraphStore`, `FeatureStore`, `ModelStore`, `JobRunner`, and `Clock` (injectable, for replay and tests).
- Create `app/platform/adapters/laptop/` with implementations: in-process bus, DuckDB+Parquet market store, SQLite graph/feature/model stores, thread-pool job runner.
- Create `app/platform/adapters/cluster/` with **stubs only** that raise `NotImplementedError("cluster adapter: see docs/ARCHITECTURE_CLUSTER.md")`.
- Create `config/profiles/laptop.yaml` and `config/profiles/cluster.yaml`. `NIRIKSHAK_PROFILE` selects one (default `laptop`).
- Add `duckdb` and `pyarrow` to requirements.
- **Fix `data/ingest/nse_bhavcopy.py`.** It still builds the old `cm{DD}{MON}{YYYY}bhav.csv.zip` URL. NSE discontinued that format on 8 July 2024 and moved to UDiFF (for example `content/cm/BhavCopy_NSE_CM_0_0_0_{YYYYMMDD}_F_0000.csv.zip`, with different column names). That's why recent dates return 404.
  - Support both formats: the old one for dates before 2024-07-08, UDiFF after.
  - **Keep URL templates in config.** Verify the current ones against the NSE "All Reports" page at build time, and don't guess.
  - Map both formats to one internal schema.
  - Tests use recorded sample files, not the network.
- **Acceptance:**
  - Swapping the profile to `cluster` fails with clear `NotImplementedError` messages, not import errors.
  - Bhavcopy parses both formats from fixtures into an identical schema.
  - All tests pass.

### Phase B — Public data ingestion + market store
- Ingest jobs for CM UDiFF bhavcopy, F&O UDiFF bhavcopy, security-wise delivery data, bulk deals, block deals, ASM/GSM lists, price-band changes and corporate announcements. Write them all through `MarketStore` to Parquet partitioned by `date`.
- Polite fetching: reuse `data/ingest/resilience.py`, cache every raw file on disk (never re-download), keep a per-host rate limit, and never bypass blocks. If a source refuses, mark it unavailable in the Sources view.
- Backfill CLI: `python -m app.ingest.backfill --from 2024-01-01 --to today`. It's resumable and idempotent.
- L0 quality gate (Part 2) as `app/ingest/quality.py`, with results stored per date and per source.
- Desktop: the Sources view shows per-source freshness, gate status and row counts.
- **Acceptance:** backfill from fixtures is idempotent (running it twice gives identical Parquet files). A broken-fixture day fails the gate and is excluded from learning. All tests pass.

### Phase C — L1 normality layer
- Add `app/nirikshak_ai/normality/` with `baselines.py`, `seasonality.py`, `peers.py` (incremental k-medoids, from scratch), `regime.py` (online k-means) and `quarantine.py`.
- Every model has `update(day_data)`, `state_dict()` / `load_state_dict()` (JSON), and deterministic seeds.
- Output a `residuals` table: per instrument per day, each feature's robust z-score vs its own baseline and vs its peers, plus the regime label.
- Desktop: a **Normality Explorer** view. Pick a stock and see a pyqtgraph chart of its price/volume/delivery with baseline bands, its peer group and today's residuals.
- **Acceptance:**
  - On synthetic data with a market-wide shock, peer residuals stay small while raw z-scores spike.
  - A slow injected pump stays anomalous with quarantine on, and becomes "normal" with quarantine off (this test demonstrates why quarantine exists).
  - Same input gives the same state.

### Phase D — New public-data detectors
- Implement the 5 T1 detectors from L2, each with a `_normal` and `_trigger` demo fixture (same pattern as `demo/sample_data/`), threshold registry entries, tests and plain-English explanations.
- The pump lifecycle state machine stores its state per instrument across days in the KB, and the explanation names the current state and how long it has lasted.
- **Acceptance:** each detector fires on its trigger fixture, doesn't fire on its normal fixture, and the noise test (like `test_alert_rate_noise.py`) stays within the ≤5% budget.

### Phase E — L3 unsupervised anomaly
- Add `app/nirikshak_ai/anomaly/half_space_trees.py` and `mahalanobis.py` (NumPy, from scratch, streaming update, JSON state).
- Optional `deep/autoencoder.py` behind `ENABLE_DEEP`. It's skipped cleanly if PyTorch isn't installed, and its tests are marked `@pytest.mark.deep`.
- Store per-feature attribution with every score.
- **Acceptance:**
  - Half-Space Trees detects injected outliers on synthetic streams (AUC > 0.85) and updates without full retraining.
  - In a test-only cross-check, its ranking agrees reasonably with `sklearn.ensemble.IsolationForest` on the same static data.

### Phase F — Daily loop + champion/challenger + benchmark
- Add `app/nirikshak_ai/daily_loop.py`, implementing Part 3 exactly. Add `benchmark.py` (the synthetic injection benchmark). Register the loop with the scheduler, and add a manual "Run daily cycle" button in the desktop app.
- KB events to add: `daily_cycle_started`, `challenger_promoted`, `challenger_rejected`, `data_gate_failed`.
- Desktop:
  - **Daily Briefing** view (shown on app open): today's ranked case list, regime, data quality, and whether the model was promoted and why.
  - **Model Lab** view: champion vs challenger metrics over time.
- **Acceptance:**
  - A 60-day replay from fixtures, run with an injected `Clock`, completes.
  - A deliberately broken challenger (for example, corrupted weights) is rejected.
  - A good one is promoted.
  - Replaying the same 60 days twice gives identical KB versions.
  - The timing log shows each step.

### (Now run build-prompt Phases 3–7)
When you reach build-prompt Phase 3, extend it:
- Snapshot L1 residuals and L3 anomaly scores into `alert_features` as well.
- Add the **weak-label head** from L4 as a separate learner set.

### Phase G — Fusion, ranking and the analyst budget
- Add `app/nirikshak_ai/fusion.py`: a transparent formula first, then online-learned weights maximising precision@K once ≥30 verdicts exist. Fusion weight changes are KB events.
- The Daily Case List and the Review Queue both use `case_priority`. Each case shows a breakdown of which layer contributed how much.
- **Acceptance:** with synthetic verdicts, the learned fusion improves precision@K over the fixed formula on a held-out replay. Fusion weights stay within bounds `[0, 1]` and sum to 1.

### Phase H — Adapting to new manipulation: emerging patterns + feature library
- **Emerging pattern discovery:** each week, cluster cases that scored high on L3 anomaly but matched **no** L2 detector (online k-means on residual vectors). Clusters that persist for ≥3 weeks with ≥5 members become **candidate patterns**.
  - Desktop **Emerging Patterns** view: members, the common feature profile, and a "Name and promote" button that creates a new pattern_type with its own L4 learner (human approval required). There's also a "Dismiss" button.
  - This is how the system adapts to manipulation styles nobody wrote a rule for.
- **Feature library:** `app/nirikshak_ai/feature_library.py` holds a predefined catalogue of candidate features (lags, ratios, rolling windows of L1 residuals).
  - The engine tracks each feature's usefulness (prequential contribution / mutual information with verdicts) and automatically activates or retires features **from this catalogue only**, at most 2 changes per week.
  - Every change is a KB event, with schema versioning per build-prompt Phase 3.
- **Acceptance:**
  - A synthetic novel pattern (injected repeatedly, matching no detector) surfaces as a candidate within the expected weeks.
  - Feature auto-selection never adds a feature outside the catalogue.
  - Rollback restores the previous feature set.

### Phase I — Scale path proof + cluster docs
- Write `docs/ARCHITECTURE_CLUSTER.md` per Part 4.
- Add a **T3 replay harness:** stream synthetic order flow (from the existing generator) through the `EventBus` into the spoofing/circular/pump detectors at increasing rates. Report measured throughput and latency on the laptop in `docs/SCALE_TEST.md`, as measured numbers only, labelled synthetic.
- Optional (`docker-compose.cluster-dev.yml`): single-node Kafka + ClickHouse plus the two matching real cluster adapters, to prove the adapter swap works end to end. Mark it optional and skip its tests unless `NIRIKSHAK_CLUSTER_DEV=1`.
- Update the README: a clear diagram of laptop vs cluster, what runs today on public data, what needs regulator access, and how Nirikshak AI adapts daily. No accuracy claims beyond measured, labelled results.
- **Acceptance:** the replay harness runs and writes measured numbers. `git grep -n "openai\|anthropic\|ollama\|transformers\|pretrained" -- app desktop` returns nothing. All tests pass.

---

## Final self-check (Claude Code must run this and paste the output into `docs/STATUS.md`)
- [ ] `python -m pytest tests/ -q` (plus `-m deep` if enabled)
- [ ] 60-day fixture replay is deterministic (same KB hash twice)
- [ ] Nightly loop timing < 15 min on the laptop profile, from the measured log
- [ ] The cluster profile fails cleanly with `NotImplementedError` (unless cluster-dev is enabled)
- [ ] The UI shows "synthetic" on every T3 and benchmark result
