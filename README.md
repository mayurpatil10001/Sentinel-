# NIRIKSHAK — Market Manipulation Surveillance and Self-Adapting Detection for Indian Markets

<div align="center">

[![Python](https://img.shields.io/badge/python-3.11-blue.svg)]()
[![Desktop](https://img.shields.io/badge/desktop-PySide6-41cd52.svg)]()
[![ML](https://img.shields.io/badge/ML-NumPy%2C%20from%20scratch-orange.svg)]()
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Status](https://img.shields.io/badge/status-research%20prototype-yellow.svg)]()

**A Windows desktop surveillance system that watches Indian market data, flags manipulation-like patterns for an analyst, and learns from the analyst's (and SEBI's) verdicts — with every self-change versioned, bounded and reversible.**

</div>

> **⚠️ Read this first.** NIRIKSHAK is a research prototype. Every alert is a **statistical outlier for analyst review — not a finding of manipulation and not a legal or regulatory determination**. All detection thresholds are labelled `UNVALIDATED_HEURISTIC`. The learning system has so far been tested **only on synthetic verdicts**; it has not yet learned from a single real analyst or SEBI verdict. SEBI case summaries below are the authors' paraphrases of public orders for research context.

---

## At a glance

| What | Status today |
|---|---|
| **Live intraday surveillance** (Fyers API, a 26-symbol watchlist: 23 large NSE equities + NIFTY 50 / BANKNIFTY / FINNIFTY) | Runs. Volume spike, price z-score, thin-volume pump, momentum reversal, sustained volume, OI concentration, plus 3 derivative detectors (OI manipulation, basis distortion, option pinning) |
| **End-of-day surveillance on public NSE files** (CM + F&O bhavcopy, delivery, bulk/block deals, ASM/GSM, price bands) | Runs daily. 5 public-data detectors + a self-adapting normality layer (L1) + unsupervised anomaly scoring (L3); the top 20 daily cases become alerts |
| **Order-level detectors** (spoofing / layering, circular trading, coordinated pump) | Code complete and tested **on synthetic order flow only** — market-wide order and account data is only available to exchanges and SEBI |
| **Nirikshak AI** (learning from human/SEBI verdicts, adaptive thresholds, versioned knowledge base) | Built and tested on **synthetic verdicts**; waiting for real reviews |
| **Real-data replay** of 2024-01-01 → today on public data | **Partial** (2024-01-01 → 2024-12-16, 236 trading days) — see [Measured results](#13-measured-results) |
| Tests | Latest recorded per-commit run: **1008 passed, 1 skipped** ([`docs/STATUS.md`](docs/STATUS.md), generated from real pytest output) |

---

## Table of Contents

1. [The problem this solves](#1-the-problem-this-solves)
2. [Real SEBI cases: the original motivation](#2-real-sebi-cases-the-original-motivation)
3. [What public data can and cannot show](#3-what-public-data-can-and-cannot-show)
4. [Architecture](#4-architecture)
5. [L0 — Data ingestion and quality gate](#5-l0--data-ingestion-and-quality-gate)
6. [L1 — Normality: what is "usual" for each stock](#6-l1--normality-what-is-usual-for-each-stock)
7. [L2 — Detectors](#7-l2--detectors)
8. [L3 — Unsupervised anomaly scoring](#8-l3--unsupervised-anomaly-scoring)
9. [The daily self-adaptation loop](#9-the-daily-self-adaptation-loop)
10. [L4 — Nirikshak AI: learning from verdicts](#10-l4--nirikshak-ai-learning-from-verdicts)
11. [L5 / L6 — Ranking and governance of self-adaptation](#11-l5--l6--ranking-and-governance-of-self-adaptation)
12. [Alerts, SAR drafts, security and the harm engine](#12-alerts-sar-drafts-security-and-the-harm-engine)
13. [Measured results](#13-measured-results)
14. [The desktop app](#14-the-desktop-app)
15. [Getting started](#15-getting-started)
16. [Tests](#16-tests)
17. [Repository structure](#17-repository-structure)
18. [Design principles](#18-design-principles)
19. [How it was built](#19-how-it-was-built)
20. [Limitations and what comes next](#20-limitations-and-what-comes-next)
21. [References](#21-references)

---

## 1. The problem this solves

Manipulation of small and illiquid Indian stocks follows a recognisable lifecycle:

```
Phase 1 — Accumulation    Connected accounts quietly build a position, each trade below disclosure
                          thresholds. Volume creeps up; delivery stays high; price is quiet.
Phase 2 — Markup          Price is pushed up — circular trades, upper circuits, "tips" to retail.
Phase 3 — Distribution    The network sells into the retail demand it created; delivery drops.
Phase 4 — Collapse        Support is withdrawn; retail holders are left with the losses.
                          SEBI investigates; orders typically follow 1–6 years later.
```

Traditional surveillance mostly notices Phase 2–3, when the damage is already done. NIRIKSHAK tries to do two things:

- **Watch earlier signals** that public data does carry — volume rising with *high* delivery while price is quiet (accumulation), volume far above usual while delivery collapses (distribution), persistent one-sided drift captured by CUSUM statistics, repeated upper circuits in an illiquid scrip while its peers don't move — and order-level patterns (spoofing, rings, coordinated buying) where order data exists.
- **Get better from every review.** Each analyst verdict (and each SEBI order outcome) teaches the system which kinds of alert tend to be real, which thresholds are too loose or too strict, and how to rank the daily case list — without ever rewriting its own code, and with every change logged and reversible.

India's retail investor base grew from about 1.4 crore registered investors in 2019 to over 16 crore in 2024. Small-cap manipulation disproportionately harms exactly these investors, which is why the system is designed around their stocks: illiquid scrips, peer-relative baselines, liquidity-aware thresholds.

---

## 2. Real SEBI cases: the original motivation

NIRIKSHAK was designed against three public, verifiable SEBI enforcement cases ([sebi.gov.in/enforcement/orders.html](https://www.sebi.gov.in/enforcement/orders.html)).

### Kavit Industries Limited (KIL) — 2019
**SEBI adjudication order, 28 Feb 2025** · manipulation 1 Aug – 23 Dec 2019 · BSE · Vijay Pujara, Ajay Pujara, Natvarbhai Vegda + 20 trading accounts.
A 20-account network made **synchronised, circular and reversal trades** — A sells to B, B to C, C back to A — creating volume and a rising chart (about +113%, ₹44 → ₹93.80) with no real change in ownership. This is exactly what `app/detection/circular_trading.py` looks for: build a directed trade graph and find closed rings (Johnson's algorithm). **Not testable with public data:** the scrip is BSE-only (its NSE absence is log-verified in `backtest/results/KIL-2019_diagnostic_v2.log`) and account-level trades are not public.

### Mauria Udyog / Hanif Shekh cluster — 2017–2020
**SEBI ex-parte interim order, 19 Jun 2023** · 222 entities barred · disgorgement **₹143.79 crore** + interest · scrips Mauria Udyog, 7NR Retail, GBL Industries, Darjeeling Ropeway, Vishal Fabrics.
The network built positions in illiquid small-caps **with every transaction below the 0.5 % bulk-deal disclosure threshold**, inflated prices by coordinated and circular trading, then ran **bulk SMS "buy" campaigns** citing the very price action it had manufactured, and sold into the retail demand. 1,900+ NSE archive fetches confirmed that none of the five scrips traded on NSE in the period (0 rows in 2,500+ daily files) — the operation ran on BSE.

### Gravity India Limited (GIL) — 2003–2004
**SEBI adjudication order ORDER/SBM/KL/2021-22/15788, 31 Mar 2022** · BSE · connected clients generated about **71 % of gross market volume** among themselves. Pre-dates reliable digital archives, but shows the same circular-trading playbook used 16 years before KIL.

### What all three demand

| Requirement | KIL-2019 | Mauria Udyog 2017–20 | GIL 2003–04 |
|---|---|---|---|
| BSE data | critical | critical | critical |
| Account-level trade data | critical | critical | critical |
| Harm estimation (once data exists) | guard-approved | guard-approved | guard-approved |
| Circular-trading / pump detector | algorithm ready | algorithm ready | algorithm ready |

Every confirmed case the project was designed around needs BSE and account-level data. That is the clearest statement of what public data cannot do — and why the project then turned to what public NSE data *can* show (sections 3–9).

---

## 3. What public data can and cannot show

| Tier | Data | Who can access it | What it unlocks here |
|---|---|---|---|
| **T1 — Public end-of-day** | NSE CM + F&O bhavcopy (UDiFF), security-wise delivery %, bulk/block deals, ASM/GSM lists, price-band changes, corporate announcements | Anyone, free | Pump lifecycle, volume–delivery divergence, bulk-deal round trips, circuit streaks, pre-announcement abnormal returns, EOD basis checks, L1/L3 models |
| **T2 — Broker** | Fyers API: quotes, daily/intraday candles, option chains, top-5 depth | One trading account | Intraday volume/price anomalies, OI concentration and decoupling, basis distortion, option pinning |
| **T3 — Regulator** | Every order event of every member, trades with client codes, PAN/KYC linkage | SEBI / exchanges only | Spoofing, layering, circular trading, collusion networks |

The laptop builds and tests the T3 code path on **synthetic** order flow (`demo/generate_synthetic_orderflow.py`) so it is ready if real access ever exists; every T3 number is labelled synthetic. Details and source-by-source limits: [`docs/NSE_ACCESS_LIMITATIONS.md`](docs/NSE_ACCESS_LIMITATIONS.md).

---

## 4. Architecture

### Ports and adapters: one brain, laptop today, cluster later

All AI code (`app/nirikshak_ai/`) talks only to seven ports (`app/platform/ports.py`): `Clock`, `EventBus`, `MarketStore`, `GraphStore`, `FeatureStore`, `ModelStore`, `JobRunner`. A profile (`config/profiles/*.yaml`) picks the adapters:

| Port | Laptop adapter (runs today) | Cluster component (design only, [`docs/ARCHITECTURE_CLUSTER.md`](docs/ARCHITECTURE_CLUSTER.md)) |
|---|---|---|
| `MarketStore` | DuckDB over date-partitioned Parquet (`ParquetMarketStore`) | Hot columnar store + data lake |
| `EventBus` | In-process, synchronous | Partitioned log (e.g. Kafka) by instrument |
| `ModelStore` / `FeatureStore` / `GraphStore` | SQLite files, JSON state only (no pickle) | Model registry, point-in-time feature store, graph store |
| `JobRunner` | Thread pool | Cluster scheduler |

The cluster adapters are stubs that raise `NotImplementedError`; the design document makes no performance claims.

### The Brain: seven layers

```
 Public NSE files ──► L0 ingest + quality gate ──► L1 normality (baselines, peers, regime, CUSUM)
 Fyers (watchlist) ─┐                                   │ residuals: "how unusual vs itself and peers"
                    │                                   ▼
                    └──────────────────────────► L2 detectors (rules) ──┐
                                                L3 anomaly (HST + Mahalanobis) ──┤
 NSE disclosures, SEBI orders ─► Intelligence: Network · Fingerprints · Forecast ┤
                                                                       ▼
                                L4 verdict learning (Nirikshak AI) ──► L5 fusion: case_priority
                                         ▲                                      │
                                         │                                      ▼
                      analyst / SEBI verdicts ◄── Review Queue ◄── Daily Case List & alerts
                                         │
                                L6 governance: versioned KB, bounded & reversible self-change
```

The full layer specification is in [`NIRIKSHAK_AI_ARCHITECTURE.md`](NIRIKSHAK_AI_ARCHITECTURE.md); the build instructions it was implemented from are in [`NIRIKSHAK_BUILD_PROMPT.md`](NIRIKSHAK_BUILD_PROMPT.md).

---

## 5. L0 — Data ingestion and quality gate

`app/ingest/` — resumable, idempotent backfill of public NSE files into the market store:

```
python -m app.ingest.backfill --from 2024-01-01 --to today
```

- **Sources** (`config/nse_sources.yaml`): CM bhavcopy (legacy and UDiFF formats detected from the header), F&O bhavcopy, security-wise delivery, bulk and block deals, ASM/GSM lists, price-band changes, corporate announcements, and NSE's trading-holiday list.
- **Polite fetching:** every raw file is cached on disk and never downloaded twice; per-host rate limits; a refusal marks the source unavailable — blocks are never bypassed.
- **Quality gate per day and source:** row counts against the recent median, required columns, price sanity; an F&O day whose settlement prices are all zero is dropped and counted; a lasting change in the file (5 consecutive days) re-baselines instead of failing forever. A day that fails the gate is excluded from learning.
- **Missing is not zero:** a feature that is absent (e.g. no F&O contract) stays missing all the way through L1–L4, never 0.
- **30-day instrument baselines** (`app/services/baseline_service.py`): average daily volume and turnover from the stored CM files; average trade size = traded quantity ÷ executed trades from the raw UDiFF file. Refreshed after every daily cycle.

---

## 6. L1 — Normality: what is "usual" for each stock

`app/nirikshak_ai/normality/` (NumPy only, deterministic, JSON state). Seven daily features per instrument: log return, log volume, delivery %, log turnover, intraday range, OI change, futures basis.

| Component | What it does |
|---|---|
| **Robust baselines** | EWMA mean + EWMA of absolute deviations (MAD-style), with bias corrections and a per-feature warm-up (20 observations) |
| **Peer groups** | Incremental k-medoids on behaviour, so a stock is compared with stocks that normally move like it; a market model is the fallback until a group is warm |
| **Market regime** | Online k-means on market-wide features; baselines are conditioned on the regime |
| **Seasonality** | Weekday / expiry-week / month-end effects |
| **Quarantine** | A day that looks anomalous does not update the baseline at full weight — otherwise a slow pump would teach the model that pumping is normal (a test shows exactly this failure with quarantine off) |
| **Scale floor and caps** | A cross-sectional floor (10 %) on each scale so a near-constant feature can't create 100σ "events"; z-scores capped at ±10, every cap logged |
| **CUSUM persistence** | One-sided CUSUM (k = 0.5, h = 5) on volume-up, delivery-down and return-up residuals: catches a slow, persistent drift no single day reveals |

Output: a `residuals` table — per instrument per day, each feature's robust z vs its own history and vs its peers, the regime, and the CUSUM values. The **Normality Explorer** screen charts a stock against its baseline bands and peer group.

---

## 7. L2 — Detectors

**11 detectors** in `app/detection/`, plus six live watchlist checks in `app/workers/detection_worker.py`. Every threshold lives in one registry ([`app/detection/threshold_registry.py`](app/detection/threshold_registry.py)) with its provenance, labelled `UNVALIDATED_HEURISTIC` — after an audit found that numbers once labelled "SEBI CASE" had no verifiable source. The exact values are not repeated here so this README cannot drift from the code.

| Detector | Data | Status | What it looks for |
|---|---|---|---|
| OI manipulation (concentration + OI–IV decoupling) | Fyers option chain | **live** | One strike holding an unusual share of OI; OI growing while IV moves the "wrong" way (needs two snapshots, so from the second scan) |
| Basis distortion | Fyers quotes + chain | **live** | Futures far from cost-of-carry fair value (`spot × (1 + r·DTE/365)`; r and DTE recorded on every signal) |
| Option pinning | Fyers option chain | **live, near expiry** | Spot held close to the max-OI strike in the last 2 days before expiry, with max-pain cross-check |
| Volume–delivery divergence | EOD public | **end of day** | Volume far above usual vs peers while delivery % is far below — volume that didn't change hands |
| Bulk/block-deal round trip | EOD public | **end of day** | The same client buying and selling a scrip via disclosed deals within days |
| Pump lifecycle | EOD public | **end of day** | A state machine per illiquid scrip: dormant → accumulation → markup → distribution → collapse, using peer residuals, upper circuits and CUSUM; the signal fires at markup, before distribution |
| Circuit streak | EOD public | **end of day** | Repeated upper circuits in an illiquid scrip while its peers don't hit circuits |
| Pre-announcement | EOD public | **end of day** | Abnormal return (market-model CAR t-stat) or volume before a price-sensitive announcement |
| Spoofing / layering | order lifecycle | **synthetic only** | Cancel-heavy, oversized orders with price impact, normalised to each instrument's order-size baseline |
| Circular trading | trades with accounts | **synthetic only** | Closed rings in the account trade graph (Johnson's algorithm) with near-zero net position |
| Coordinated pump | orders with accounts | **synthetic only** | Many (often dormant) accounts buying one illiquid scrip at once, each below disclosure size |

**Live watchlist checks** (on completed daily sessions from Fyers candles): volume spike, price z-score, thin-volume pump, momentum reversal, sustained volume, OI concentration. Session dates are computed in Asia/Kolkata from the candle timestamps.

**Near-misses.** Every check whose key value reached ≥ 70 % of its firing threshold without firing is recorded in `detector_candidates` (never an alert). Analysts review a random sample in the **Near-misses** screen; confirmed near-misses are the only evidence that can make a threshold *looser*.

---

## 8. L3 — Unsupervised anomaly scoring

`app/nirikshak_ai/anomaly/` — from scratch in NumPy, streaming updates, JSON state:

- **Half-Space Trees** on the five cash-market features (AUC > 0.85 on synthetic outlier streams; ranking agrees with scikit-learn's IsolationForest in a test-only cross-check).
- **Masked Mahalanobis distance** per peer group (missing features masked, never zero-filled), falling back to a market model until a group is warm.
- **Per-feature attribution** on every score ("most unusual: OI change, futures basis").
- Optional **PyTorch sequence autoencoder** behind `ENABLE_DEEP` (skipped cleanly when PyTorch isn't installed).

**How the final scoring rule was chosen.** Four ways of fusing the model outputs were compared on 20 real trading days (2024) with synthetic manipulation templates injected into real data, sized at 3σ / 5σ / 8σ of each feature's real spread. The promotion metric is medium-strength recall@100 **on the case list analysts actually see**:

| Scoring config | Case-list recall@100 (medium) | L3-only recall@100 |
|---|---|---|
| Mean of model z | 0.74 | 0.59 |
| **Coverage-weighted percentile (chosen)** | **0.79** | 0.47 |
| Bonferroni specialist + CUSUM | 0.47 | 0.47 |
| Empirical per-channel calibration | 0.50 | 0.50 |

All numbers are **SYNTHETIC injections** — a regression test of the models, not real-world accuracy. Full tables, per-template results and the reasoning: [`docs/BENCHMARK_DIAGNOSIS.md`](docs/BENCHMARK_DIAGNOSIS.md).

---

## 9. The daily self-adaptation loop

`app/nirikshak_ai/daily_loop.py`, run after NSE publishes end-of-day files (scheduled, or **Daily Briefing → Run daily cycle**), at most once per date across processes:

1. **Ingest + gate** today's files (a failed gate = learn nothing, keep yesterday's model).
2. **Score** with the champion (L1 residuals, L3 anomaly), run the public-data detectors.
3. **Adapt**: a challenger copy learns today's data.
4. **Evaluate**: both are scored on synthetic injections into today's real data; the challenger is **rejected** if its case-list recall falls by more than 0.05, its state is corrupted, or it suddenly produces > 3× the usual number of cases.
5. **Promote or keep**, writing a KB event either way.
6. **Report**: the Daily Briefing (cases, regime, data quality, decision and why).
7. **After the cycle**: refresh instrument baselines; promote the **top 20 cases into `eod_daily` alerts** (so analysts can review them and their verdicts count); learn weak labels; cluster unexplained anomalies (emerging patterns).

Each case carries a **case priority with a layer breakdown** (detector, anomaly, AI head, weak head, persistence) and the L3 winning channel.

---

## 10. L4 — Nirikshak AI: learning from verdicts

An online-learning decision engine, built from scratch in NumPy (no ML libraries, no LLMs, no pickle). It is **not** a chatbot and never rewrites its own code — it changes only its knowledge and parameters.

**Five non-negotiable principles**

1. **Labels come only from people and SEBI** — analyst verdicts (Review Queue, or closing an alert with an outcome) and imported SEBI order outcomes, in an append-only `verdicts` table. The engine's own outputs are never labels.
2. **Features are frozen at detection time** (`alert_features`): detector features, context (liquidity bucket, days to expiry, session time, demo flag), the instrument's L1 residuals, CUSUM values and L3 score from the day *before* the alert — no look-ahead.
3. **Event-sourced knowledge**: the state is rebuilt by replaying the verdict log with fixed seeds; rebuilding gives bit-identical state.
4. **Every self-change is bounded, logged and reversible.**
5. **Every output is explainable**: probability, top contributing features, similar past cases, KB version, number of verdicts learned from.

**The learners.** Online logistic regression (AdaGrad, L2, NaN-masked; matches scikit-learn's SGD to 1e-6 in tests) and online Gaussian Naive Bayes (weighted Welford), combined by a **Hedge** ensemble with **online Platt** calibration — one set per pattern plus a global set, blended by verdict count. Evaluation is **prequential** (each verdict is predicted before it is learned): log-loss, Brier, precision@0.5, calibration error. **Drift**: Page-Hinkley on log-loss and ADWIN on the positive rate; on drift the learning rate is raised temporarily and the UI warns. A separate **weak-label head** learns from public signals (the scrip entering ASM/GSM or a price-band cut within 30 days) and never counts toward activation.

**Verdict rules.** Corrections supersede (never edit); a SEBI order overrides an analyst verdict; "inconclusive" is stored but never trained on; weights analyst 1.0, SEBI final 3.0, SEBI interim 2.0; **no reviewer may hold more than 60 % of a pattern's training weight**. A pattern's model is *active* only after **30 verdicts with at least 8 of each outcome**; until then the UI shows "AI not yet trained for this pattern (n/30 verdicts)".

**What the analyst sees:** *"Estimated probability an analyst/SEBI would confirm: 62% (n=140, kb v318)"* — never "confidence that a crime occurred". Whenever any learned verdict came from demo data: **"Trained on synthetic/demo verdicts."**

---

## 11. L5 / L6 — Ranking and governance of self-adaptation

**L5 fusion** (`fusion.py`): `case_priority` combines detector score, anomaly score, the verdict head (when active), the weak head and the three CUSUM channels. It starts as a transparent formula (which orders exactly like the earlier anomaly + detector rule) and, once 30 reviewed cases exist, learns weights online to maximise **precision@20** (the analyst's daily budget), moving at most 0.05 of weight per step; weights stay in [0, 1] and sum to 1. On synthetic verdicts the learned fusion beats the fixed formula on held-out data, and the CUSUM channels earn weight when persistence drives the label.

**L6 governance** (`ai_service.py`, `threshold_service.py`, `knowledge_base.py`):

| Mechanism | Rule |
|---|---|
| **Versioned knowledge base** | Every change is a numbered `kb_versions` event: verdict learned, drift, threshold proposed / applied / rejected, fusion weights changed, feature activated / retired, pattern promoted, rollback, freeze. Snapshots every 50 versions speed up rebuilds |
| **Rollback / freeze / export** | Rollback writes a new event and keeps history; rolled-back verdicts are never silently re-learned; freeze records verdicts but learns nothing; audit export/import as JSON |
| **Automatic safety rollback** | If log-loss over the last 50 verdicts is > 25 % worse than 50 updates earlier, learners roll back and threshold adaptation freezes |
| **Adaptive thresholds** | Per threshold × segment (liquidity bucket × instrument type). A Beta posterior of precision proposes *stricter* when its 90 % upper bound < 0.5 with ≥ 20 reviewed alerts; ≥ 3 confirmed near-misses propose *looser*. At most 10 % per change, within fixed min/max, once per 7 days, never with < 20 reviewed samples. **Default mode: suggest — a human approves each one.** The registry file is never edited; adapted values stay `UNVALIDATED_HEURISTIC (adapted from N verdicts)` |
| **Feature library** | A fixed catalogue of 23 derived features (5-day means, maxima, lags of L1 residuals); features are activated or retired by mutual information with verdicts, **only from the catalogue**, at most 2 changes a week |
| **Emerging patterns** | Weekly clustering of cases with high L3 anomaly that **no** rule detector explains; a cluster seen in ≥ 3 weeks with ≥ 5 members becomes a candidate. Only a human can name and promote it (it then gets its own learner and its matches become alerts) or dismiss it |

---

## 12. Alerts, SAR drafts, security and the harm engine

**Alert lifecycle** (`app/alerts/manager.py`): open → investigating → escalated → closed (plus open → closed, closed → open), every change with a reason of ≥ 20 characters; closing records an outcome (confirmed manipulation / false positive / inconclusive) that becomes an analyst verdict. Alerts are deduplicated on `(instrument, pattern, event_date)` with an atomic upsert (50/50 concurrent stress runs pass). Three escalation tiers by score (≥ 0.45 / ≥ 0.70 / ≥ 0.85).

**Draft SAR** (`sebi_report.py`): an 8-section dossier (reference, entity and instrument, PFUTP regulation references, quantitative evidence, timeline, accounts, pattern explanation and false-positive notes, sign-off) for view and .txt/.pdf export. **NIRIKSHAK never files anything with SEBI**; every draft needs human sign-off. PFUTP clause text appears only in the SAR export, never in alert rows.

**Security and privacy** (`app/security/`): salted SHA-256 account pseudonymisation for logs and exports; every evidence access audited (who, when, why); 7-year retention with logged deletions; the Fyers secret is read from `.env` only and never shown or stored in settings; a pre-commit scanner blocks committed secrets. In live mode a guard refuses to write synthetic or test symbols, and the test suite always runs against a throw-away database with no access to the real broker token.

**Harm quantification** (`app/harm_estimation/`) — runs only for cases on a hard-coded allow-list of SEBI-confirmed manipulation (or `SYNTHETIC_` scenarios); every call is audit-logged. Method: MacKinlay (1997) market-model event study — OLS over a 200-day estimation window that never overlaps the event, abnormal returns with actual market returns, CAR with a 95 % confidence interval (Brown & Warner 1985), a counterfactual price path, and per-trade harm **ranges** (the code cannot print a central estimate without its interval). Implemented in NumPy and checked against recorded SciPy/statsmodels results. Injected CAR = +30 % is recovered inside its 95 % CI in tests. Real-case runs (KIL, Mauria Udyog) are guard-approved but blocked by the BSE data gap.

**Backtest against the real SEBI cases** (`backtest/`): 1,900+ real archive requests, every claim tied to an on-disk log (results without a log file are automatically downgraded to INCONCLUSIVE). All three cases: **UNTESTABLE** on NSE data (BSE-only or pre-archive). Negative control: 90 real large-cap trading days (RELIANCE, TCS, HDFCBANK, INFY, ICICIBANK), 0 flagged by the OHLCV detectors. See [`backtest/REPORT.md`](backtest/REPORT.md).

---

## 13. Measured results

Every number here comes from a generated report; none is typed by hand.

### Real-data replay — **partial** ([`docs/REAL_DATA_RUN.md`](docs/REAL_DATA_RUN.md))
Public NSE data 2024-01-01 → 2026-11-27 is backfilled (716 CM days, 590 F&O days, 734 delivery days). The full replay stopped after **236 trading days (2024-01-01 → 2024-12-16)** on low memory; it predates later fixes and must be re-run fresh. From those days: challenger **promoted 224 / rejected 12** (all for the case-volume check); median **57 cases/day** above the case threshold (list capped at 20); median cycle **8.1 s**; detector signals: volume–delivery divergence 7,895, circuit streak 4,185, pump lifecycle 217, bulk-deal round trip 0 and pre-announcement 0 (no history for those sources). **Two issues the partial run exposed and the report states openly:** top cases with anomaly z of 70–160 driven by OI-change/basis features that only appear from October 2024 (a model artifact of a feature appearing, not real 70σ events), and a synthetic benchmark recall@20 of 0.00 on those days. Later commits added the per-feature warm-up, scale floor and z-cap aimed at exactly this; the re-run will show whether they worked. **No case in the report has been reviewed; none is a finding.**

### Synthetic benchmark — section 8 and [`docs/BENCHMARK_DIAGNOSIS.md`](docs/BENCHMARK_DIAGNOSIS.md)

### Order-level (T3) code path on synthetic order flow ([`docs/SCALE_TEST.md`](docs/SCALE_TEST.md))
Laptop (12 logical CPUs), 40 instruments × 6 windows = 10,368 events through the in-process event bus into the spoofing, pump and circular detectors: **~67,000 events/s** sustained; window detection latency p50 0.52 ms, p95 0.80 ms; 24 of 24 injected patterns of each type flagged. **SYNTHETIC** — it measures the code path on this machine, not detection quality.

### Live market check (30 Nov 2026)
With a valid Fyers session: quotes parse correctly (a recorded response is a test fixture), daily candles are stamped 00:00 UTC and intraday candles 03:45–09:45 UTC, and all session dates map to the correct IST date.

---

## 14. The desktop app

A native Windows app (`desktop/`, PySide6 + pyqtgraph, no web views). Run `python -m desktop`, or build `Nirikshak.exe` with `build_desktop.bat`. Settings and the database live in `%APPDATA%\Nirikshak\`.

| Screen | What it shows |
|---|---|
| **Home** | Open alerts by severity, last scan, detectors on real data (8 of 11), instruments; **review queue, AI state, daily cycle, market-data freshness, near-misses to review** (each tile opens its screen); Fyers session, Scan now, priority alerts, scan history, highest-scoring instruments |
| **Watchlist** | Live quotes (LTP, change, volume) and Scan now |
| **Alerts** | Filter by pattern, severity, status and **source**; detail with explanation, scores, AI estimate, status history, evidence log (audited), draft SAR |
| **Instruments / Detectors / Backtest / Sources / Audit / System** | Instrument baselines; all 11 detectors with live / end-of-day / synthetic-only status and thresholds; SEBI case backtest; data-source health and last successful fetch; evidence-access log; database, scheduler and the last recorded test run (from `docs/STATUS.md`) |
| **Normality** | A stock's features against its baseline bands and peer group |
| **Daily Briefing / Model Lab** | Today's ranked case list with layer breakdown, regime, data quality, promote/reject decision; champion vs challenger over time |
| **Review Queue** | Open alerts without a verdict — **"Most uncertain first"** (best for teaching the AI) or **"Most urgent first"** (case priority); explanation, context checks (news, corporate actions, market move, expiry, bulk-deal clients, delivery, ASM/GSM) with a suggestion that is never a verdict, top features, similar cases; keys 1/2/3 write a verdict |
| **Network Map / Fingerprint Library / Risk Forecast** | Entities linked through exchange and SEBI disclosures; past confirmed cases that today's stocks are compared with; which stocks look most exposed, and why. Associations and forecasts, never accusations |
| **Near-misses** | Random sample of checks that almost fired (live, end-of-day, derivative) to review |
| **SEBI Import** | Published SEBI orders to review (nothing is used until confirmed); CSV of SEBI order outcomes → preview matches and unmatched rows → write verdicts |
| **AI Knowledge** | KB timeline, diff between versions, rollback, freeze, export (all confirmed) |
| **Threshold Proposals** | Pending changes with evidence and posterior; approve / reject; base vs adapted values |
| **AI Health** | Verdicts per pattern, active models, ensemble weights, metrics with their verdict window, calibration curve (0–1 axes), drift and safety-rollback warnings, fusion weights |
| **Emerging Patterns** | Candidate clusters of unexplained anomalies; name-and-promote or dismiss |

Honesty rules are enforced by `tests/test_desktop_honesty.py` over every user-visible string: no fabricated metrics, no "confidence" wording, "Rule Score" never presented as a probability, legacy ML scores shown as "— (removed legacy model)", demo data labelled SAMPLE DATA, AI text always with its verdict count.

---

## 15. Getting started

**Requirements:** Windows (the desktop app; the backend also runs on Linux/macOS), Python 3.11, ~8 GB RAM.

```bash
git clone https://github.com/mayurpatil10001/Sentinel-.git
cd Sentinel
python -m venv .venv
.venv\Scripts\activate                     # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-desktop.txt    # desktop app
pip install -r requirements-brokers.txt    # optional: Fyers / Kite SDKs
```

**`.env`** in the project root (never committed):

```bash
ACCOUNT_ID_SALT=<long random secret>          # pseudonymisation of account IDs
FYERS_APP_ID=<your app id>                    # optional: live data
FYERS_SECRET_ID=<your secret>                 # read from .env only, never shown in the app
FYERS_REDIRECT_URI=https://trade.fyers.in/api-login/redirect-uri/index.html
SENTINEL_API_KEY=<long random string>         # required by the HTTP API's state-changing endpoints
```

**Run**

```bash
python -m desktop                                   # the app (log in to Fyers from the app)
python -m app.ingest.backfill --from 2024-01-01 --to today   # public NSE data → var/nirikshak/
python -m app.main                                  # optional headless API on 127.0.0.1:8000 (/docs)
python demo/run_demo.py                             # synthetic end-to-end demo, no exchange access
```

In the app's **Settings**: reviewer name (recorded on verdicts), market data folder (defaults to the backfill in `var/nirikshak` when present), scan interval, live/demo mode. The app keeps its own models beside its database and never writes into the replay's outputs; when a finished replay exists it offers once to copy the replay's champion model.

**Real-data replay** (long; run overnight):

```bat
cd /d D:\Sentinel
set NIRIKSHAK_DATA_DIR=D:\Sentinel\var\nirikshak
set DATABASE_URL=sqlite:///D:/Sentinel/var/real_run_alerts.db
.venv\Scripts\python -m tools.real_data_replay --fresh
.venv\Scripts\python -m tools.real_data_report
```

Other tools: `tools/t3_replay.py --write` (synthetic scale test), `tools/benchmark_diagnosis.py` + `tools/diagnosis_summary.py` (scoring comparison), `tools/regen_status.py` (STATUS.md from a real test run).

---

## 16. Tests

```bash
pytest tests/ -q -n auto -m "not slow"     # fast suite (between changes)
pytest tests/ -q -n auto                   # per-commit suite
pytest tests/ -q -m nightly -n 2           # the two 60-day replay tests
pytest tests/ -q -m live                   # real network calls (deselected by default)
```

The latest measured run (command, counts, duration) is in [`docs/STATUS.md`](docs/STATUS.md), generated by `tools/regen_status.py` from real pytest output. Notable suites:

| Area | Tests |
|---|---|
| Honesty of every UI string | `test_desktop_honesty.py` |
| Noise budget (≤ 5 % false alerts on 300 heavy-tailed noise series; measured 4.3 %) | `test_alert_rate_noise.py` |
| L1 normality, quarantine, missing ≠ zero | `test_normality_*`, `test_missing_not_zero.py` |
| L3 anomaly, benchmark sizing, specialist/CUSUM, empirical calibration | `test_anomaly_phase_e.py`, `test_benchmark_sizing.py`, `test_specialist_cusum.py`, `test_empirical_calibration.py` |
| Daily loop: champion/challenger, deterministic replay, memory flat over cycles | `test_daily_loop_phase_f.py`, `test_daily_cycle_*` |
| Nirikshak AI phases 3–7, fusion, emerging patterns, feature library | `test_ai_phase3…7.py`, `test_fusion_phase_g.py`, `test_phase_h.py` |
| Near-misses, eod_daily alerts, live-test fixes, IST session dates | `test_near_miss_eod.py`, `test_eod_daily_alerts.py`, `test_live_findings_2026_11_30.py`, `test_session_dates_ist.py` |
| Harm engine known-answer tests | `test_harm_estimation.py` |
| Security: secrets, PII, retention | `test_security_secrets.py`, `test_security_pii.py` |
| Concurrency, DB failure, malformed data | `tests/stress/` |

---

## 17. Repository structure

```
Sentinel/
├── app/
│   ├── alerts/              lifecycle, dedup, escalation, draft SAR
│   ├── api/                 FastAPI routes (headless server)
│   ├── db/                  SQLAlchemy models, additive migrations
│   ├── detection/           11 detectors, threshold registry, near-miss capture, evidence slices
│   ├── harm_estimation/     allow-list guard, NumPy event study, per-trade harm ranges
│   ├── ingest/              public NSE sources, quality gate, holidays, resumable backfill
│   ├── nirikshak_ai/
│   │   ├── normality/       L1: baselines, peers, regime, seasonality, quarantine, CUSUM
│   │   ├── anomaly/         L3: Half-Space Trees, Mahalanobis, optional deep autoencoder
│   │   ├── learners/        L4: logistic, Naive Bayes, Hedge, Platt
│   │   ├── daily_loop.py    champion/challenger cycle      benchmark.py   synthetic injections
│   │   ├── engine.py        verdict-learning engine        fusion.py      L5 case priority
│   │   ├── drift.py  metrics.py  case_memory.py  thresholds.py  knowledge_base.py
│   │   └── feature_library.py  emerging.py  schema.py  explain.py
│   ├── platform/            ports, laptop adapters, cluster stubs, profiles
│   ├── security/            PII hashing, evidence-access audit, retention
│   ├── services/            all business logic used by the app and API
│   └── workers/             live watchlist detection worker
├── backtest/                real SEBI-case backtest with log-file integrity rule
├── config/                  profiles, daily loop, Nirikshak AI, NSE sources
├── data/ingest/             Fyers adapter, NSE bhavcopy/option-chain parsers, resilience
├── demo/                    synthetic order flow and demo pipeline
├── desktop/                 PySide6 app: views, widgets, settings, workers
├── docs/                    STATUS, PROGRESS, METHODOLOGY, REAL_DATA_RUN, BENCHMARK_DIAGNOSIS,
│                            SCALE_TEST, ARCHITECTURE_CLUSTER, NSE_ACCESS_LIMITATIONS, …
├── tests/                   ~900 tests (+ stress/, fixtures/)
├── tools/                   real-data replay/report, benchmark diagnosis, T3 replay, STATUS generator
├── NIRIKSHAK_BUILD_PROMPT.md       NIRIKSHAK_AI_ARCHITECTURE.md       NIRIKSHAK_JKL_SPEC.md
└── requirements*.txt  build_desktop.bat  pytest.ini
```

---

## 18. Design principles

Enforced in code and tests, not aspirational:

1. **Honest about data.** Nothing is silently replaced with synthetic data; a failed fetch is an error, a missing value stays missing. Synthetic results are labelled synthetic everywhere.
2. **Every claim has a paper trail.** STATUS numbers come from real test runs; reports are generated from stored results; backtest conclusions need an on-disk log.
3. **Thresholds are heuristics until proven.** One registry, every value `UNVALIDATED_HEURISTIC`, changed only by approved, bounded, logged proposals.
4. **The machine learns only from people and SEBI**, never from its own outputs; features are frozen at detection time.
5. **Every self-change is versioned and reversible**, and the system rolls itself back when it gets worse.
6. **No implied accusations.** Alerts are outliers for review; harm estimates run only on SEBI-confirmed cases and always carry confidence intervals; demo scenarios use fictional names.
7. **Privacy by default.** Pseudonymised IDs, audited evidence access, secrets only in `.env`, tests isolated from real data and credentials.
8. **No black boxes.** NumPy models written from scratch with JSON state — no pickle, no LLM, no pretrained weights.

---

## 19. How it was built

The project was built in phases, each ending with a passing test suite, a commit and an entry in [`docs/PROGRESS.md`](docs/PROGRESS.md):

| Phase | What it added |
|---|---|
| 0–2 | Bug fixes from an external audit (14 findings, [`docs/STATUS.md`](docs/STATUS.md)); service layer; native desktop app at feature parity with the retired HTML dashboard |
| A–B | Ports/adapters/profiles; public NSE ingestion, market store, quality gate, backfill |
| C | L1 normality layer and Normality Explorer |
| D | Five public-data detectors (noise-tested) |
| E | L3 unsupervised anomaly; NSE holiday download |
| F | Daily loop, champion/challenger, synthetic benchmark, Daily Briefing, Model Lab |
| Fixes | Memory-flat daily cycles, F&O gate, missing ≠ zero, warm-up, scale floor, benchmark redesign, four-way scoring comparison |
| 3–7 | Nirikshak AI: frozen features and verdicts, online learners, engine with drift, adaptive thresholds and versioned KB, AI desktop screens |
| G–I | L5 fusion, emerging patterns + feature library, cluster design + T3 scale test |
| After | Near-misses for all detectors, Review Queue ordering, daily cases → `eod_daily` alerts, live-market fixes (quotes, baselines, data folder, leak guard), IST session dates |
| J–L | Entity network and Presentation mode, SEBI order review and fingerprint library, risk forecast ([`NIRIKSHAK_JKL_SPEC.md`](NIRIKSHAK_JKL_SPEC.md)) |

---

## 20. Limitations and what comes next

| Limitation | Effect | Path forward |
|---|---|---|
| No real verdicts yet | The AI is untrained on real reviews; fusion and thresholds still run on their fixed starting values | Review the `eod_daily` and live alerts in the Review Queue; import SEBI order outcomes |
| Real-data replay is partial and predates later fixes | No full-period evidence yet that the L1/L3 fixes removed the feature-appearance artifact | Re-run `tools.real_data_replay --fresh`, then the report |
| BSE data missing | All three motivating SEBI cases are untestable | A BSE bhavcopy fetcher |
| No account-level or order-book data | Spoofing, circular trading and coordinated pump run on synthetic data only | Exchange/SEBI data access (the cluster design is ready for it) |
| Historical option chains and some public sources have no archive | OI/pinning can't be backtested; bulk/block deals and ASM/GSM history start from the backfill date | Archive forward from now |
| Thresholds unvalidated | Real false-positive / false-negative rates are unknown | Reviewed alerts + near-misses feed the adaptive-threshold proposals |
| Laptop resources | ~8 GB RAM limits replay length and parallel tests | Run the replay overnight; tests run with fewer workers |

---

## 21. References

**Regulation:** SEBI Act 1992 (ss. 11B, 12A); SEBI (Prohibition of Fraudulent and Unfair Trade Practices) Regulations 2003, Regs 3–4; SEBI Circular ISD/CIR/RR/AML/2/06; SEBI ASM/GSM framework circulars; SEBI Stock Brokers Regulations 1992 (record retention); SCRA 1956 s. 12A.

**SEBI orders (public):** Kavit Industries Ltd, adjudication order 28 Feb 2025 · Mauria Udyog / Hanif Shekh cluster, ex-parte ad-interim order 19 Jun 2023 · Gravity India Ltd, ORDER/SBM/KL/2021-22/15788, 31 Mar 2022.

**Methods:**
MacKinlay (1997) *Event Studies in Economics and Finance*, J. Econ. Lit. 35(1) ·
Brown & Warner (1985) *Using daily stock returns*, J. Fin. Econ. 14(1) ·
Johnson (1975) *Finding all the elementary circuits of a directed graph*, SIAM J. Comput. 4(1) ·
Tan, Ting & Liu (2011) *Fast anomaly detection for streaming data* (Half-Space Trees), IJCAI ·
Liu, Ting & Zhou (2008) *Isolation Forest*, ICDM ·
Page (1954) *Continuous inspection schemes* (CUSUM / Page-Hinkley), Biometrika ·
Bifet & Gavaldà (2007) *Learning from time-changing data with adaptive windowing* (ADWIN), SDM ·
Freund & Schapire (1997) *A decision-theoretic generalization of on-line learning* (Hedge), JCSS ·
Duchi, Hazan & Singer (2011) *Adaptive subgradient methods* (AdaGrad), JMLR ·
Platt (1999) *Probabilistic outputs for support vector machines* ·
Aggarwal & Wu (2006) *Stock market manipulations*, J. Business 79(4) ·
Comerton-Forde & Putniņš (2015) *Stock price manipulation: prevalence and determinants*, Rev. Finance 19(4) ·
Ni, Pearson & Poteshman (2005) *Stock price clustering on option expiration dates*, J. Fin. Econ. 78(1) ·
Aitken, Cumming & Zhan (2015) *Exchange trading rules, surveillance and suspected insider trading*, J. Bank. Fin. 52.

---

MIT License — see [LICENSE](LICENSE).

> **Disclaimer.** NIRIKSHAK's outputs are not financial advice, legal determinations or regulatory findings. All scores are statistical indicators requiring analyst review. Any operational use requires independent validation, expert review, compliance with SEBI regulations and appropriate authorisation.
