# NIRIKSHAK — Phases J, K, L: Network Map · Operator Fingerprinting · Manipulation Forecast

> **For Claude Code.** This extends `NIRIKSHAK_BUILD_PROMPT.md` and `NIRIKSHAK_AI_ARCHITECTURE.md`. All their global rules still apply:
> - plan first, keep the tests green, commit and push after each phase, log in `docs/PROGRESS.md`
> - no pickle, no external AI APIs, no LLMs, no pretrained models; NumPy for the core
> - honest UI, deterministic replays, every self-change written as a KB event
>
> **Run order:** J → K → L. Work continuously. Stop only under the agreed conditions (failing tests you can't fix, a decision the specs don't cover, data deletion or a change to live-scan behaviour, low memory).
> Start by saving this file in the repo root as `NIRIKSHAK_JKL_SPEC.md` and committing it.

---

## The idea

SEBI cases are almost never one account in one stock. They involve **groups of connected entities**, using **repeatable playbooks**, aimed at **stocks with particular weaknesses**. These three phases teach Nirikshak to see all three:

| Phase | Question it answers | Output |
|---|---|---|
| **J — Network map** | *Who is connected to whom, according to public disclosures?* | Entity graph, suspicious clusters, network proximity score per stock |
| **K — Operator fingerprinting** | *Does this look like a known playbook?* | Library of case "DNA" + "resembles case X" matches |
| **L — Manipulation forecast** | *Which stocks are likely targets next?* | Calibrated 30/90-day target-risk score per stock |

All three feed L5 fusion as new components, and appear in case explanations and the desktop app.

---

## Non-negotiable guardrails (read before Phase J)

These phases handle **names of real people and companies**, so the rules are stricter than anywhere else in the project.

1. **Only regulatory and market disclosures.** Allowed sources are exchange and SEBI publications only: bulk/block deals, shareholding patterns, promoter pledge and SAST disclosures, insider-trading (PIT) disclosures, SEBI enforcement orders, and exchange surveillance lists.
   - **Never** scrape or join social media, phone numbers, personal addresses, email, or people-search sites.
   - **Never** use MCA director data in this phase. Its addresses and personal details are out of scope.
2. **Association is not accusation.** Every place a network link, fingerprint match or forecast appears must say: *"Statistical association from public disclosures. Not an allegation of wrongdoing."* `tests/test_desktop_honesty.py` must check for this wording.
3. **Names are tokenised by default.** Entity names are stored once in an `entities` table, and everywhere else (UI, exports, logs) they appear as tokens like `ENT-7f3a`. Revealing a real name needs an explicit "Reveal" click. Every reveal writes an audit row (who, when, entity, reason), reusing `app/security/` patterns.
4. **Forecasts are never alerts.** A high target-risk score raises **watch priority** only. It never creates an alert on its own, and never goes into a SAR.
5. **Polite data access.** Cache every raw file, rate-limit per host, never get around a block. If a source refuses or its terms forbid automated access, mark it unavailable in the Sources view and carry on without it.
6. **No dossiers.** The UI shows entity relationships *as they relate to market activity*: which stocks, which disclosures, which dates. It never shows a profile page of a person.

---

## Phase J — Public entity network map

### J1. Data ingestion (via the existing `MarketStore` / ingestion framework, with the L0 quality gate)
| Source | What we keep | History |
|---|---|---|
| Bulk & block deals (NSE + BSE) | date, symbol, client name, buy/sell, qty, price | **Check whether NSE's bulk-deal report accepts a date range, and check BSE's bulk-deal archive.** Backfill as far as allowed; otherwise build up daily |
| Shareholding pattern (quarterly, via exchange corporate filings) | public shareholders ≥1% by name, promoter group members, % held | backfill 2024→ |
| Promoter pledge / encumbrance disclosures | promoter entity, symbol, % pledged, date | backfill 2024→ |
| Insider trading (PIT) disclosures | person/entity, category, symbol, buy/sell, qty, date | backfill 2024→ |
| SEBI enforcement orders (index + PDFs) | order ref, date, URL, scrips, **noticee names as listed**, outcome | backfill as many years as the site allows; see K1 |

- Keep URL templates in config, and verify each source against the live site before building, as with UDiFF. Store raw files and parse into Parquet.
- PDF text extraction may use `pypdf`, which is a parser, not AI. Scanned PDFs without text are marked `needs_manual` and skipped.

### J2. Entity resolution (from scratch)
- Normalise names: uppercase, strip punctuation, expand/strip legal suffixes (PVT LTD, LIMITED, LLP, HUF, & CO), collapse spaces, transliterate common variants.
- Block by first token plus a length bucket, then score with token-set Jaccard and character-trigram similarity.
- Auto-merge at ≥ 0.92. Send 0.80–0.92 to a **human review queue** in the desktop app (Merge / Keep separate). Below 0.80, keep separate.
- Every merge and split is an append-only `entity_resolution_events` row. The entity graph can be rebuilt by replaying it. Merges can be undone.

### J3. Graph
- **Nodes:** entities, stocks.
- **Edges**, typed and dated, each with its source document:
  - `traded_in` (bulk/block deal)
  - `counterparty_same_day` (A bought and B sold the same stock on the same day in bulk/block deals)
  - `co_holder` (both ≥1% holders of the same stock in the same quarter)
  - `promoter_of`
  - `pledged_in`
  - `insider_in`
  - `named_together_in_sebi_order` (strongest)
- Store everything through the `GraphStore` port (SQLite adjacency on the laptop).
- Edge weights decay over time: a configurable half-life, default 180 days.

### J4. Suspicious-cluster detection (NumPy, from scratch)
- Project onto an entity–entity graph (shared stocks within a time window).
- **Communities:** Louvain or label propagation, written from scratch, seeded for determinism.
- **Cluster features:** size, density, number of distinct stocks, time synchronicity (entities entering and leaving the same stocks within N days), share of illiquid/small-cap stocks, round-trip counterparty edges, and how many members appear in SEBI orders.
- **Score clusters** with the existing L3 machinery (robust z and percentile across all clusters) and record the winning feature.
- **Network proximity score per stock:** a personalised-PageRank-style diffusion from entities named in SEBI orders and from high-scoring clusters to stocks. Compute it daily and feed it to L5.

### J5. Desktop — **Network Map** view
- Interactive graph using `QGraphicsScene` (no web view). Force-directed layout written from scratch, with positions cached per day.
- Start from a stock or a cluster and expand neighbours one hop at a time. Filter by edge type and date range. Click an edge to see its source document.
- Tokenised labels; Reveal needs a reason and is audited.
- Cluster list with scores and the association disclaimer.

**Acceptance:**
- Entity-resolution tests cover suffix variants, transliteration and the human-review band, and merges are reversible.
- On a synthetic fixture with a planted ring of 6 entities rotating through 4 illiquid stocks, the ring is the top cluster and its stocks get the highest proximity.
- Replay gives an identical graph.
- The honesty test checks the disclaimer and tokenisation.
- A test proves the forbidden source types listed in guardrail 1 have no ingestion code.

---

## Phase K — Operator fingerprinting

### K1. Case library from SEBI orders (also fixes the label shortage)
- From the J1 order index, extract **rule-based only**:
  - order ref and date
  - scrip names and codes
  - the investigation period ("period from … to …")
  - noticees (names as listed)
  - pattern keywords mapped to pattern_type (circular / synchronised / reversal trades → `circular_trading`; price rise with SMS or tips → `coordinated_pump`; and so on)
  - outcome (interim / final / disposed)
- Show every extraction in a **SEBI Order Review** screen to confirm or correct before it's used. Confirmed orders become:
  - verdicts via the existing `import_sebi_orders()` path, wherever matching alerts exist
  - **case library entries** (always)
- For each case whose scrip has **NSE** data, backfill the bhavcopy for the investigation period plus 60 days either side. Pre-July-2024 dates use the old format, which the Phase A fix supports. **BSE-only cases** are stored, marked `no_price_data`, and used only for the network (J) and target-profile (L) features.

### K2. Case DNA
For every case with price data, and every confirmed `confirmed_manipulation` verdict, build a fingerprint with 4 parts:
1. **Shape:** a daily multivariate sequence over the case window: L1 peer residuals of return, volume and delivery %, CUSUM channels, circuit hits, and pump-lifecycle state. Z-normalised and resampled to 40 steps.
2. **Target profile:** stock traits at case start (market cap bucket, free float, promoter %, pledge %, liquidity, sector).
3. **Rotation:** the order and spacing of the stocks hit by the same entities, where the network links them.
4. **Entities:** the set of resolved entity tokens (from J).

### K3. Matching (from scratch)
- **Shape similarity:** multivariate DTW with a Sakoe-Chiba band (10%). Use an LB_Keogh lower bound to prune. NumPy only.
- **Profile similarity:** cosine on standardised traits.
- **Entity overlap:** weighted Jaccard over resolved tokens.
- **Rotation similarity:** edit distance on rotation sequences.
- **Combined match score:** weighted, with weights in config. Once there are ≥30 verdicts on matched cases, learn the weights online through the existing learners (a KB event on each change).
- **Daily:** for every stock with an open case or a pump-lifecycle state ≥ accumulation, compare its *partial* trajectory against the library, using prefix-DTW so a pump can match **before it's complete**.
- **Output:** the top 3 matches with score, the matched case ref, which part of the DNA matched most, and a plain-language reason: *"Trajectory over the last 18 days resembles the build-up phase of [case ref]; target profile similar; no entity overlap."*

### K4. Desktop
- **Fingerprint Library** view: cases with source order link, DNA chart (the 40-step shape), and status (confirmed / no_price_data).
- **Alerts / case detail:** a "Resembles" panel showing the matched case trajectories overlaid on the current stock's (pyqtgraph).
- **SEBI Order Review** screen (K1).

**Acceptance:**
- DTW matches a reference implementation on fixtures (a test-only check against a slow pure-Python DTW).
- A planted synthetic case is matched to itself and to a time-stretched copy, and prefix matching finds it at 50% completion.
- The extraction parser passes on 10 recorded SEBI order text fixtures with expected fields.
- The fingerprint library is rebuildable from events.

---

## Phase L — Manipulation forecast ("weather")

### L1. What's predicted
**Target risk**: the probability that a stock becomes a manipulation target within **30 days** and within **90 days**.

Labels (each with source and weight, as in Phase 3):
- confirmed verdicts (weight 1.0)
- SEBI orders naming the scrip with a period starting in the window (weight 3.0)
- **weak labels**, kept in a separate head as with L4:
  - entry into ASM/GSM lists
  - an exchange price-band cut
  - a pump-lifecycle state reaching `markup`

### L2. Features (point-in-time correct: only data available on that date)
- **Structure:** market-cap bucket, free float %, promoter holding %, change in promoter holding, pledge %, change in pledge.
- **Liquidity:** median turnover, delivery % baseline, days with zero trades.
- **History:** previous surveillance-list entries and exits (exit within the last 60 days is a known risk window), previous alerts, previous verdicts.
- **Network (J):** network proximity score, number of disclosed entities linked to high-scoring clusters.
- **Fingerprint (K):** best partial match score.
- **Market:** regime (L1) and sector-relative performance.

### L3. Model
- Reuse the online learners (logistic + Naive Bayes + ensemble + calibration), with a **separate model set** named `forecast_30d` / `forecast_90d`.
- **Training** happens with a delay: a forecast made on day *t* can only be scored once day *t+30* / *t+90* has passed. The daily loop keeps a `forecast_ledger` of predictions and resolves them when their horizon ends. **No look-ahead**, which a test must prove.
- **Evaluation:** prequential, on resolved forecasts only. Track Brier score, calibration (ECE) and precision@50.
- **Cold start:** until ≥30 positive resolved labels exist, show a transparent **rule-based risk index** (a weighted sum of the structural and history features, with weights in config) and label it *"Rule-based risk index — model not yet trained (N/30 resolved)"*.

### L4. Use
- Feeds L5 fusion as a small **prior** (a configurable cap of 10% of case priority), so a forecast can raise attention but never create a case on its own.
- **The Daily Briefing** gets a "Forecast" section with the top 25 at-risk stocks, each with its top 3 drivers.

### L5. Desktop — **Risk Forecast** view
- Heatmap grid of stocks by sector × market-cap bucket, coloured by 30-day risk, with hover drivers. Use QGraphicsScene or pyqtgraph.
- Watchlist button: "Add to scan watchlist".
- Calibration chart, with resolved-forecast counts always visible.
- Disclaimer on screen: *"Forecast of elevated risk based on public data. Not evidence of manipulation."*

**Acceptance:**
- The look-ahead test passes: shuffling future data doesn't change past forecasts.
- The ledger resolves correctly at both horizons.
- Cold-start shows the rule index with the label.
- On synthetic data where structure drives targeting, the model beats the rule index on held-out Brier score.
- The fusion cap holds: forecast alone can never push a stock into the case list.

---

## Integration with what already exists
- **L5 fusion:** add components `network_proximity` (J), `fingerprint_match` (K) and `forecast_prior` (L, capped), all with breakdown and winning-channel reporting.
- **Explanations** (`explain.py`): add network, resemblance and forecast sentences, each with its disclaimer.
- **Daily loop:** add the steps J (graph update, clusters, proximity), K (match open trajectories) and L (forecast + resolve ledger) after scoring and before the challenger. A failure in any of them is logged and skipped; it never blocks the cycle.
- **Benchmark:** add one planted-ring template (J) and one replayed-case template (K: inject a stored case's shape into a quiet stock). Report them only; they don't decide promotion yet.
- **Feature library (H):** register the new candidate features so auto-selection can use them.
- **README diagram:** add the three components under L2/L5, and an "Intelligence" layer box: Network · Fingerprints · Forecast.

## Final check (after L)
- [ ] Fast, per-commit and nightly suites green. `docs/STATUS.md` regenerated.
- [ ] `git grep` finds no ingestion of forbidden source types (guardrail 1).
- [ ] Every visible name is tokenised unless revealed, and every reveal is audited.
- [ ] The no-look-ahead test passes.
- [ ] Real-data run: report the number of resolved entities, clusters, SEBI orders extracted and confirmed, cases with price data, and forecast coverage, in `docs/REAL_DATA_RUN.md` (appendix "J/K/L").
