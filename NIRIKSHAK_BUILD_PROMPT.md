# NIRIKSHAK — Build Instructions for Claude Code

> **How to use this file:** put it in the repo root. In Claude Code, say:
> *"Read NIRIKSHAK_BUILD_PROMPT.md. Do Phase 0 only. Stop when its acceptance checks pass."*
> Then run the next phase in a new message. **One phase at a time.** Don't let it run all phases in one go.

---

## 0. Context (read first)

You are working on **NIRIKSHAK** (repo folder `sentinel-`), a Python 3.11 market-manipulation surveillance system for Indian markets.

Current state:
- **Backend:** FastAPI app in `app/main.py`, with 9 routers in `app/api/` (instruments, alerts_ext, audit, system, backtest_api, live_market, live_detect, reports, legacy routes).
- **Database:** SQLAlchemy 2.0 with SQLite. Models are in `app/db/models.py`: `Instrument`, `Order`, `Trade`, `Alert`, `ScanRun`, `OptionChainSnapshot`.
- **Detectors** (`app/detection/`): `spoofing`, `circular_trading`, `coordinated_pump`, `oi_manipulation`, `option_pinning`, `basis_distortion`. Thresholds live in `app/detection/threshold_registry.py`, and every one is labelled `UNVALIDATED_HEURISTIC`.
- **Live data:** Fyers API v3 (`data/ingest/fyers_auth.py`, `app/detection/fyers_adapters.py`). Only the OI, pinning and basis detectors run on live data. Spoofing, circular and pump need market-wide order/account data, which no broker API provides, so they run on synthetic/demo data only.
- **Scheduler:** APScheduler `AsyncIOScheduler` in `app/scheduler.py`.
- **Alerts:** `app/alerts/manager.py::create_or_update_alert()` is the single path that creates alerts (it handles dedup on `(instrument_id, pattern_type, event_date)`).
- **"ML":** `app/ml/` contains an Isolation Forest that was renamed to "rule score rescaling", plus a classifier that is not in use. Models are loaded with `pickle`.
- **UI:** a browser dashboard, `dashboard/static/index.html` (about 2,900 lines). It has 9 views: home, watchlist, alerts, instruments, detectors, backtest, sources, audit, system.
- **Tests:** about 506 pytest tests under `tests/`. Several of them check that the UI doesn't make dishonest claims (`test_phase6_frontend_honesty.py`, `test_phase7_frontend_e13_e14.py`).
- The primary dev machine is **Windows**.

### The goal (three parts, in order)
1. **Phase 0:** fix known bugs and clean up the repo.
2. **Phases 1–2:** replace the browser dashboard with a **native desktop application (PySide6 / Qt)**. No browser, no embedded web view.
3. **Phases 3–7:** build **Nirikshak AI**, a self-adaptive learning engine written **from scratch in Python + NumPy**. No external AI APIs, no Ollama, no LLMs, no pretrained models. It learns continuously from verdicts on alerts and updates its own knowledge base without batch retraining.

### Global rules (apply to every phase)
- **Python 3.11. NumPy is the only numeric dependency allowed in the AI core.** scikit-learn may only be used inside tests, to cross-check your implementations.
- **No `pickle` anywhere.** Persist models and knowledge as JSON or SQLite rows, so they can be inspected and diffed.
- **Never weaken the honesty rules.** Don't put fabricated numbers, "ML confidence" labels or regulatory claims in the UI. If something is unvalidated, say so in the UI.
- **The whole test suite must pass at the end of every phase:** `python -m pytest tests/ -q`. When a test checks the old HTML and the UI has moved, port the check to the new UI. Don't just delete it.
- **Commit at the end of each phase** with a clear message like `phase-N: <summary>`. Update `docs/STATUS.md` with real test output only. Never type a test count by hand.
- **Keep business logic out of the UI.** The desktop app and the optional HTTP API both call the same service layer.
- Before writing code in each phase, **show a short plan** (files to add or change, new tables, risks) and then proceed.
- If something in this document conflicts with the actual code, **stop and tell me** instead of guessing.

---

## Phase 0 — Bug fixes and cleanup

1. **Spoofing price impact is wrong** (`app/detection/spoofing.py`). Today `price_impact_pct` is the range of the account's *own order prices*, which is not market impact.
   - Change `detect_spoofing_for_account()` to accept an optional `market_prices: list[tuple[datetime, float]]` (LTP/trade prices for the instrument during the window).
   - Price impact = the market price move between when the first large cancelled order was placed and when it was cancelled.
   - If no market prices are given, set `price_impact_pct = None`. Skip the price-impact condition and weight in that case, and say so in `explanation`.
   - Update the callers and the tests.
2. **Non-overlapping windows** in `run_spoofing_detection()`. Switch to sliding windows (step = `window_minutes / 3`), then merge overlapping signals for the same account into one signal with the max score.
3. **`order_ids`** should list one ID per distinct order (the resolved orders), not every event row.
4. **Remove pickle.** Replace `pickle.load` in `app/ml/scorer.py`, `app/ml/ohlcv_scorer.py` and `app/ml/manipulation_classifier.py`. Either delete the unused classifier, or save its parameters as JSON. Delete `app/ml/models/ohlcv/isolation_forest.pkl` and stop tracking it.
5. **Repo cleanup:**
   - Add `graphify-out/` to `.gitignore` and remove it from tracking.
   - Move `scripts/debug2.py`, `scripts/debug_detection.py`, `scripts/patch_dashboard_detection.py`, `backtest/DIAGNOSTIC_before_rerun.py`, `backtest/diag_symbol_repr.py` and `backtest/rerun_case_c2.py` into `tools/archive/`, or delete them if nothing imports them.
   - Add a `LICENSE` file (MIT, matching the README badge).
   - Replace the hand-typed test-count badge in the README with a plain statement, or remove it.
6. **API hardening** (the API stays available in headless mode):
   - Default bind is `127.0.0.1`.
   - CORS allows only `http://127.0.0.1` / `http://localhost` origins.
   - Every state-changing endpoint (POST/PATCH/DELETE) requires an `X-API-Key` header that matches the `NIRIKSHAK_API_KEY` env var. If the var isn't set, those endpoints return 503 with a clear message.
   - Add tests for all of this.

**Acceptance:** all tests pass. There's a new test showing that spoofing with flat market prices and a wide spread of the account's own order prices does NOT trigger on price impact. `git grep pickle` returns nothing in `app/`.

---

## Phase 1 — Service layer and desktop skeleton

### 1a. Service layer
- Create `app/services/`, with one module per domain: `alerts_service.py`, `instruments_service.py`, `scan_service.py`, `live_service.py`, `audit_service.py`, `system_service.py`, `backtest_service.py`, `reports_service.py`.
- Move the logic out of the FastAPI route functions into plain functions that take a DB session and typed arguments and return Pydantic schemas or dataclasses.
- Route functions become thin wrappers. Existing API tests must still pass unchanged.

### 1b. Background work without asyncio
- Replace `AsyncIOScheduler` with `BackgroundScheduler` (thread-based). Expose `start_scheduler()`, `stop_scheduler()` and `scheduler_status()` from `app/scheduler.py` so they work both inside the desktop app and inside uvicorn.
- Each job opens and closes its own DB session. Use SQLite WAL mode (`PRAGMA journal_mode=WAL`) and `check_same_thread=False`.

### 1c. Desktop app skeleton
- Add `desktop/` with this structure:
  ```
  desktop/
    __main__.py          # python -m desktop
    app.py               # QApplication, theme, main window
    main_window.py       # sidebar nav + QStackedWidget
    workers.py           # QThreadPool/QRunnable helpers; never block the UI thread
    models/              # QAbstractTableModel subclasses (alerts, instruments, scan runs, audit)
    views/               # one QWidget per screen
    widgets/             # reusable: severity badge, stat tile, disclaimer banner, chart wrappers
    resources/           # icons, qss stylesheet
  ```
- Dependencies: `PySide6`, and `pyqtgraph` for charts. **Do not use `QtWebEngine`.**
- Main window: left sidebar with the same 9 sections as the HTML dashboard, a status bar (Fyers auth state, last scan time, scheduler state, DB path), and a menu bar (File → Export, Settings, Quit; Help → About / Limitations).
- Every DB or network call runs in a worker thread and reports back through Qt signals. The UI must never freeze.
- Settings dialog: DB path, scan interval, mode (live/demo), Fyers app ID and redirect URI. Secrets are read from `.env` only. **Never show or store the secret in the UI or in settings files.**
- Dark theme via a QSS stylesheet. Keep it consistent and readable: large tables with sortable columns, monospace font for numbers.

**Acceptance:** `python -m desktop` opens a window with the navigation and an empty stub for each view. The status bar shows real scheduler state. Add tests with `pytest-qt` for: the window opens, nav switches views, and a worker that raises an error shows an error dialog instead of crashing.

---

## Phase 2 — Port all screens to native Qt (feature parity)

Port each HTML view to a Qt view that calls the service layer directly, with no HTTP. For each view, first read the matching `<section id="pane-...">` in `dashboard/static/index.html` and its JS, and list what it shows.

| View | Must include |
|---|---|
| Home | stat tiles (open alerts by severity, last scan, detectors active), recent alerts table, scan-run history chart |
| Watchlist | instruments being scanned, last scan result per symbol, "Scan now" button (runs in a worker) |
| Alerts | filterable/sortable table (severity, pattern, status, date, source), a detail panel with the explanation, an evidence log, and status change. Escalation produces a **draft** SAR via `app/alerts/sebi_report.py` |
| Instruments | table plus detail |
| Detectors | each detector, its data source, whether it's **live or synthetic-only**, its thresholds, and their `UNVALIDATED_HEURISTIC` status |
| Backtest | results from `backtest/results/*.json`, with the honest "untestable" verdicts shown prominently |
| Sources | data-source health |
| Audit | access/audit log table |
| System | engineering health, DB stats, scheduler controls |

**Fyers login:** "Login to Fyers" opens the login URL in the user's **system browser** (`QDesktopServices.openUrl`) and shows a dialog where the user pastes the redirect URL or auth code. That's the only browser use, and it's for broker login only.

**Exports:** CSV export of any table; SAR draft export to `.docx` or `.pdf`, reusing existing report code.

**Honesty port:** create `tests/test_desktop_honesty.py`. It applies the same rules as `test_phase6_frontend_honesty.py` and `test_phase7_frontend_e13_e14.py` to all user-visible strings in `desktop/` (scan `.py` files for string literals plus any `.ui`/`.qss`): no "ML Confidence", no hardcoded latency or ingest numbers, no PFUTP clause text in live alert rows, no "institutional"/"national terminal" claims.

**Retire the HTML dashboard:** once parity is confirmed, delete `dashboard/static/`, `console/` and `start_dashboard.bat`. Remove the `/dashboard` static mount. Keep the FastAPI app as an optional headless mode (`python -m app.main`). Replace the old HTML honesty tests with the desktop ones.

**Packaging:** add `packaging/nirikshak.spec` for PyInstaller (one-folder build, Windows `.exe`, app icon) and a `build_desktop.bat`. The database and logs go in `%APPDATA%/Nirikshak/`, not next to the exe.

**Acceptance:** every view works with demo data (`SENTINEL_MODE=demo`). The PyInstaller build launches on Windows. All tests pass.

---

## Phases 3–7 — Nirikshak AI

### What Nirikshak AI is (and is not)
- **It is:** an online-learning decision engine. It (a) remembers every reviewed case, (b) learns a probability that an alert is real manipulation from verdicts given by humans or SEBI, (c) adapts detector thresholds per instrument segment, and (d) records every change to its own knowledge as a versioned, reversible event.
- **It is not:** a chatbot, an LLM, or code that rewrites its own source. **The engine modifies its knowledge and parameters, never its code.**

### The five non-negotiable principles
1. **It learns only from external verdicts.** The engine's own predictions or detector firings are **never** used as training labels. Labels come only from the `verdicts` table: analyst decisions in the desktop app, or imported SEBI order outcomes. (Learning from its own outputs creates a self-confirming loop.)
2. **Features are frozen at detection time.** When an alert is created, snapshot its feature vector and store it. Learning always uses that snapshot, never features recomputed later. (This prevents label leakage.)
3. **Event-sourced knowledge.** The verdict log is append-only. All knowledge-base state must be rebuildable by replaying the verdict log in order, with fixed seeds. Rebuilding gives the same result every time, and rollback means "replay up to version N".
4. **Every self-change is bounded, logged and reversible.** Each automatic change records the old value, new value, reason, evidence (verdict IDs) and before/after metrics. Hard limits apply (Phase 6).
5. **Every output is explainable.** Each AI score comes with its top contributing features, the most similar past cases, the knowledge-base version, and how many verdicts it has learned from.

### Package layout
```
app/nirikshak_ai/
  __init__.py
  schema.py         # feature schema v1, versioned; context features
  store.py          # SQLAlchemy tables + JSON (de)serialisation of model state
  verdicts.py       # record verdicts (analyst / SEBI), validation, weighting
  case_memory.py    # case-based reasoning: similarity search over past cases
  learners/
    base.py         # OnlineLearner interface: predict_proba(x), update(x, y, w), state_dict(), load_state_dict()
    logistic.py     # online logistic regression (SGD/AdaGrad, L2), from scratch
    naive_bayes.py  # online Gaussian NB with Welford running mean/var
    hoeffding.py    # (optional, Phase 5+) Hoeffding tree, from scratch
    ensemble.py     # Hedge / multiplicative-weights ensemble over learners
    calibration.py  # online Platt scaling
  thresholds.py     # adaptive thresholds per (detector, threshold, segment)
  drift.py          # Page-Hinkley and ADWIN drift detectors, from scratch
  knowledge_base.py # versioned KB: apply change, diff, rollback, replay
  engine.py         # NirikshakEngine facade: score_alert(), learn_from_verdict(), rebuild(), status()
  explain.py        # contributions + similar cases → human-readable explanation
  metrics.py        # prequential (test-then-train) evaluation: log-loss, Brier, precision@k, ECE
```

---

## Phase 3 — Data foundation: features, verdicts, case memory

**New tables** (create them via the existing additive migration style in `app/db/session.py`):
- `alert_features`: `alert_id` (FK, unique), `schema_version`, `features` (JSON list of floats), `feature_names` (JSON), `context` (JSON: instrument_type, liquidity_bucket, days_to_expiry, minute_of_session, weekday, source live/demo), `created_at`.
- `verdicts` (append-only; **no UPDATE or DELETE** in code): `id`, `alert_id`, `label` (`confirmed_manipulation` | `false_positive` | `inconclusive`), `source` (`analyst` | `sebi_order`), `reviewer` (string), `weight` (float), `sebi_order_ref`, `sebi_order_date`, `sebi_order_url`, `notes`, `created_at`, `supersedes_verdict_id` (nullable; corrections are new rows pointing at the old one).
- `cases`: one row per alert that has an effective verdict. Columns: alert_id, features snapshot, context, effective label, effective weight, pattern_type, instrument_id, event_date.

**Feature schema v1:** reuse the 20 features in `app/ml/features.py::FEATURE_NAMES`. Add context features encoded as numbers (liquidity bucket one-hot, normalised DTE, session-time sin/cos, live/demo flag). Store the schema version on every snapshot. Write a migration hook for future schema versions; old cases stay usable by padding missing features with NaN and masking them.

**Hook into alert creation:** in `create_or_update_alert()`, after the alert is created, compute and store the `alert_features` snapshot. This must not break dedup: on update, keep the **first** snapshot and log the newer one in a JSON `history` field.

**Verdict rules:**
- Effective label for an alert = the latest non-superseded verdict.
- A `sebi_order` verdict overrides an analyst verdict. `inconclusive` verdicts are stored but never used for training.
- Default weights: analyst 1.0, SEBI final order 3.0, SEBI interim order 2.0. Put these in config, not hardcoded.
- **Per-reviewer influence cap:** no single reviewer may account for more than 60% of the total training weight for any pattern_type. Scale their weights down if they exceed it.

**SEBI import:** `verdicts.import_sebi_orders(csv_path)` with columns `order_ref, order_date, order_url, order_type(final|interim), symbol, exchange, period_start, period_end, pattern_type, outcome(confirmed|dismissed)`. It finds alerts for that symbol whose `event_date` falls in the period and pattern_type matches, then writes verdicts. Unmatched rows are reported, never invented.

**Case memory** (`case_memory.py`):
- Similarity = cosine on standardised features (running mean/std via Welford), with NaN masking.
- `similar(features, k=5, pattern_type=None)` returns cases with similarity score, label and a short reason ("3 of 5 nearest past cases were confirmed").
- Brute-force NumPy is fine up to about 50k cases. Add a simple pattern_type pre-filter. Keep the interface stable so an index can be added later.

**Acceptance:** tests cover snapshot-on-create, an immutable verdict log (attempting an update raises an error), supersede logic, SEBI override, the reviewer cap, CSV import matching (including no-match), and similarity correctness on a toy dataset.

---

## Phase 4 — Online learners (from scratch)

Implement in NumPy only. Each learner implements:
```python
class OnlineLearner:
    def predict_proba(self, x: np.ndarray) -> float: ...
    def update(self, x: np.ndarray, y: int, w: float = 1.0) -> None: ...
    def state_dict(self) -> dict: ...          # JSON-serialisable
    def load_state_dict(self, d: dict) -> None: ...
```

1. **Online logistic regression:** AdaGrad per-coordinate learning rates, L2 regularisation, an intercept, and NaN-masked inputs (a missing feature contributes 0 and gets no gradient). Class imbalance is handled with sample weights, w × (1 / running class frequency), capped at 10.
2. **Online Gaussian Naive Bayes:** Welford mean/variance per class and feature, variance floor, Laplace-smoothed priors.
3. **Hedge ensemble:** keeps a weight per learner and updates it with `w_i *= exp(-eta * logloss_i)` after each verdict, then normalises. Expose the weights in status.
4. **Online Platt calibration** on the ensemble output.
5. **Prequential evaluation** (`metrics.py`): for every verdict, **predict first, then update** (test-then-train). Keep rolling metrics over the last 200 verdicts and over all time: log-loss, Brier score, precision at 0.5, and expected calibration error.
6. **Cold start:** a model is "active" for a pattern_type only after at least 30 effective verdicts with at least 8 of each class. Until then, `score_alert` returns `status="insufficient_evidence"` and the UI shows the rule score only, with the text "AI not yet trained for this pattern (N/30 verdicts)".
7. Use one model set per pattern_type, plus a global model for pattern types with few verdicts. Blend them by verdict count.

**Tests:**
- On synthetic separable data, each learner reaches log-loss below 0.3 after 500 updates.
- Logistic regression agrees with `sklearn.linear_model.SGDClassifier(loss="log_loss")` within tolerance on the same stream (test-only import).
- `state_dict` → JSON → `load_state_dict` round-trip gives identical predictions.
- Replaying the same verdict stream twice gives bit-identical states.
- Cold-start gating works.

---

## Phase 5 — Engine, explanations and drift

**`engine.py` — `NirikshakEngine`** (one instance per process, thread-safe with a lock):
- `score_alert(alert_id) -> AIAssessment`. Returns: `probability` (calibrated), `status` (`active` | `insufficient_evidence`), `top_features` (logistic contributions w_i × x_i, top 5 with names), `similar_cases` (from case memory), `kb_version`, `trained_on_n`, and `explanation` (plain text).
- `learn_from_verdict(verdict_id)`, called whenever a verdict is written. Steps: prequential predict → record metric → update learners → update ensemble weights → update calibration → update case memory → update drift detectors → write a KB version entry.
- `rebuild(up_to_version=None)` replays the verdict log from empty state.
- `status()` returns verdict counts per pattern, active/inactive models, ensemble weights, rolling metrics, drift state and the current KB version.

**Store AI output on alerts:** add nullable columns `ai_probability`, `ai_status`, `ai_kb_version`, `ai_explanation`, `ai_scored_at`. Score new alerts right after creation, and rescore open alerts when the KB version changes (in a background job).

**Drift** (`drift.py`):
- Page-Hinkley on the prequential log-loss stream, and ADWIN on the positive-label rate, per pattern_type.
- When drift is detected: (1) record a `drift_detected` KB event, (2) temporarily increase the learning rate (×2, decaying back over 100 updates), (3) show a warning in the UI.
- Drift **never** triggers an automatic threshold change by itself.

**Acceptance:** an end-to-end test creates 60 synthetic alerts, adds verdicts, and checks that the probability becomes active, that explanations list real feature names, that similar cases are returned, and that rebuild gives identical state. A test injects a label-distribution shift and checks that drift is detected within a reasonable number of updates.

---

## Phase 6 — Adaptive thresholds and the versioned knowledge base

### Near-miss logging (required, or thresholds can only ever go up)
- Detectors must also log **near-misses**: candidate windows where any key value reached at least 70% of its threshold but the detector did not fire.
- Store them in a `detector_candidates` table with raw values and features. Near-misses are **not alerts** and are not shown as alerts.
- Analysts can review a random sample of near-misses (Phase 7 UI). This is the only way the engine can learn that a threshold is too strict.

### Adaptive thresholds (`thresholds.py`)
- Unit of adaptation: `(threshold_name, segment)`, where segment = liquidity bucket × instrument_type.
- For each unit, keep a **Beta posterior** of precision for alerts above the current threshold, and of the "miss rate" for reviewed near-misses that were confirmed.
- **Proposal rule:**
  - If the posterior 90% upper bound on precision is below `target_precision` (config, default 0.5) with at least 20 reviewed alerts, propose **raising** the threshold.
  - If at least 3 reviewed near-misses in that segment are confirmed manipulation, propose **lowering** it.
- **Hard limits:**
  - Every threshold gets `min`, `max` and `max_step_pct` (default 10% per change) added to its entry in `threshold_registry.py`.
  - At most one change per unit per 7 days.
  - A change is never made with fewer than 20 reviewed samples.
- **Modes** (setting): `suggest` (default) creates a pending proposal that a human approves in the UI; `auto` applies it immediately. Both write a KB version entry.
- Detectors read thresholds through a resolver: `threshold_registry.get(name, segment=None)` returns the active adapted value if there is one, otherwise the base value. The base registry file is **never** edited by the engine. Adapted values live in the DB.
- Every adapted threshold still shows as `UNVALIDATED_HEURISTIC (adapted from N verdicts)` in the UI.

### Knowledge base (`knowledge_base.py`)
- `kb_versions` table: `version` (int, monotonically increasing), `created_at`, `event_type` (`verdict_learned` | `threshold_proposed` | `threshold_applied` | `threshold_rejected` | `drift_detected` | `rollback` | `freeze` | `unfreeze`), `actor` (`engine` | reviewer name), `payload` (JSON diff: old/new), `evidence` (verdict IDs), `metrics_before`, `metrics_after`.
- `kb_snapshots` table: full JSON state of all learners, calibration, thresholds and normaliser stats, saved every 50 versions to speed up rebuild.
- Operations:
  - `diff(v1, v2)`.
  - `rollback(to_version)`, which writes a `rollback` event. It doesn't delete history.
  - `freeze()` / `unfreeze()`: when frozen, verdicts are still recorded but no learning or threshold changes happen.
  - `export(path)` / `import(path)` for audit, as JSON.
- **Automatic safety rollback:** if rolling log-loss over the last 50 verdicts gets more than 25% worse than at the version 50 updates earlier, automatically roll back learners to that version, freeze threshold adaptation, and raise a UI alert. Log all of this.

**Acceptance:** tests show that:
- A threshold cannot move more than `max_step_pct` or outside `[min, max]`.
- Fewer than 20 samples produces no proposal.
- Near-miss confirmations can lower a threshold.
- `suggest` mode doesn't change detector behaviour until approved.
- Rollback restores identical predictions.
- Freeze blocks learning.
- The automatic safety rollback fires on an injected bad-label stream.
- The base `threshold_registry.py` file is unchanged after all of the above.

---

## Phase 7 — Desktop UI for Nirikshak AI

Add these views or panels:
1. **Review Queue** (the most important screen): open alerts ranked by uncertainty first (probability closest to 0.5), then by severity. For each item, show the explanation, rule score, AI probability (or "insufficient evidence"), top features and similar past cases. Buttons: **Confirmed manipulation / False positive / Inconclusive**, a notes field, and keyboard shortcuts (1/2/3). The reviewer name comes from settings. Writing a verdict calls `engine.learn_from_verdict` in a worker.
2. **Near-miss sampler:** random sample of near-misses to review, with the same buttons.
3. **SEBI Import:** pick a CSV, preview matches, confirm, and show the unmatched rows.
4. **AI Knowledge:** KB version timeline (filterable by event type) with a diff viewer between two versions, plus Rollback / Freeze / Export buttons (each with a confirm dialog).
5. **Threshold Proposals:** pending proposals with evidence (counts, posterior, affected segment) and **Approve / Reject** buttons, plus the current adapted vs base values.
6. **AI Health:** verdicts per pattern, active models, ensemble weights, rolling metrics (log-loss, Brier, calibration curve via pyqtgraph), and drift warnings.
7. **Alerts view update:** add an "AI" column showing `62% (n=140, kb v318)` or `— (12/30 verdicts)`. Its tooltip says: *"Learned from N human/SEBI verdicts. Not a legal determination."*

**Honesty rules for AI text in the UI** (add to `tests/test_desktop_honesty.py`):
- Never show "accuracy" without the number of verdicts and the metric window.
- Never label the AI probability as "confidence that a crime occurred". It's "estimated probability an analyst/SEBI would confirm".
- Show "trained on synthetic/demo data" whenever the verdicts came from demo-mode alerts.

**Acceptance:** with demo data, a user can review 40 alerts in the Review Queue, see the AI become active for a pattern, approve a threshold proposal, roll back to an earlier version, and see the predictions revert. All tests pass. Update the README "Machine Learning Layer" section to describe exactly what was built, with no exaggeration.

---

## Final checklist (after Phase 7)
- [ ] `python -m pytest tests/ -q` passes. `docs/STATUS.md` updated from real output.
- [ ] `python -m desktop` runs, and the PyInstaller build runs on Windows.
- [ ] `git grep -n "pickle\|QtWebEngine\|openai\|anthropic\|ollama" -- app desktop` returns nothing.
- [ ] Deleting all AI tables except `verdicts` and running `engine.rebuild()` reproduces the same KB state and predictions.
- [ ] README reframed: live detection covers derivatives (OI, pinning, basis); order-level detectors (spoofing, circular, pump) run only on synthetic data until exchange-level data is available; Nirikshak AI learns from human/SEBI verdicts.
