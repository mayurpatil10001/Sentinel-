# NIRIKSHAK: AIML-Powered Financial Market Surveillance and Manipulation Detection System
## Project Status

> **Generated:** 2026-12-04 22:17 IST (Phases J, K and L complete)  
> **Method:** Numbers copied from a real `pytest` run. No value typed by hand.  
> **Suite command:** `.venv\Scripts\python -m pytest tests/ -q --tb=short -n 2` (xdist, 2 workers; Python 3.11.9 venv: requirements.txt + requirements-desktop.txt, no broker SDK, no PyTorch). Warning counts are summed per worker under xdist.  
> **Result (last run):** `1080 passed, 1 skipped, 12 warnings in 623.27s (0:10:23)`

---

## Audit Findings — Resolution Status

The table below tracks the 14 findings (E1–E14) from the external audit.  
**Verified** = reproduced the finding AND confirmed the fix with a command whose output is in the commit log.  
**Unverified** = requires live Fyers API token during market hours.

| ID | Finding | Status | Commit |
|---|---|---|---|
| E1 | Old Fyers app secret in git history (commits 720b9ad, 6f68912, 93f727e) | ⚠️ **Partial** — Secret rotated by user. R3-A: scanner files (`tests/test_security_secrets.py`, `.github/hooks/pre-commit`) no longer contain literal credential values; structural patterns used instead; `scripts/install_hooks.sh` created; CI hook test added. History purge pending user action (see `docs/SECURITY_HISTORY_REWRITE.md` — Step 0 must be run AFTER this commit). GitHub may still cache old objects via PR refs; contact GitHub Support after force-push. | — |
| E2 | Token stored as plain JSON at repo root `.fyers_token.json`; path wrong in docs | ✅ Fixed — default path `~/.sentinel/fyers_token.json` (outside repo), env override `SENTINEL_TOKEN_PATH`; gitignored under `**/.fyers_token.json` | `543c54e` |
| E3 | `pip install -r requirements.txt` fails: `requests==2.32.3` vs broker SDK conflict | ✅ Fixed — requests pin loosened; broker SDKs moved to `requirements-brokers.txt` | `cdde3f0` |
| E4 | Full suite not 471 green; collection errors without broker SDK | ✅ Fixed — broker-SDK tests marked/skipped; suite now **1080 passed, 1 skipped** (skip = optional broker SDK not installed) | `cdde3f0` |
| E5 | `test_concurrent_same_window_detection_produces_one_alert` fails 5/6 runs | ✅ Fixed — passes 50/50 consecutive runs | `cdde3f0` |
| E6 | UNIQUE constraint on `(instrument_id, pattern_type, event_date)` bypassed when `event_date=NULL` | ✅ Fixed — `event_date NOT NULL`, `create_or_update_alert()` enforced everywhere. Phase 0: same-day re-fire no longer crashes (`670a5fa`); old DBs backfilled with IST dates, collisions merged and audited, unique index ensured (`b84255e`) | `cdde3f0`, `670a5fa`, `b84255e` |
| E7 | `pytest` modifies tracked files (`guard_audit.log`, `phase8_calibration.json`) | ✅ Fixed — audit log → `runtime/`; calibration JSON gitignored; cleanliness test added | `543c54e` |
| E8 | `phase8_calibration.json` evaluated ZERO symbol-days (1 symbol, 5 bars, `insufficient_bars`) | ⚠️ **Partial** — "Backtest runs with synthetic mock data only (1,200 symbol-days evaluated = 15 symbols × 80 evaluable sessions; 90 total bars − 10 MIN_HISTORY_DAYS baseline). Synthetic replay says nothing about real-market alert rates. Real Fyers backtest requires a valid token during market hours. NOT counted as fixed per R3-D." | `870a463` |
| E9 | 55/300 synthetic noise series triggered alerts (18.3%); 51 from `price_anomaly` | ⚠️ **Partial** — noise rate: **4.3%** (G1: Student-t df=4, seed 7+i) / **0.3%** (G2: Gaussian, seed 42+i). Both meet ≤5% budget. Real-data FP rate unverified (E8 still open). Sensitivity grid in `docs/SENSITIVITY_GRID.md`. | `870a463` |
| E10 | Isolation Forest trained on detector output scores, not raw OHLCV — cannot flag sessions rules missed | ✅ **Resolved: models removed; replaced by Nirikshak AI (build prompt Phases 3–7).** The serialized Isolation Forest, its metadata, and its training script are deleted. `OHLCVScorer.score()` returns `(None, "rule_only")`; alerts carry `ml_anomaly_score=None`. `git grep -n pickle -- app` returns nothing (tested). | `2a50e6c` |
| E11 | Stage-2 classifier had label leakage; "calibrated probability" meaningless | ✅ **Resolved: models removed; replaced by Nirikshak AI (build prompt Phases 3–7).** `manipulation_classifier.py` and `train_classifier.py` deleted. | `2a50e6c` |
| E12 | UI column labelled "ML Confidence", showing `a.score` even on heuristic-only | ✅ Fixed — column renamed to **Rule Score** / **Combined Rule Score**; with no ML model, the ML/combined value now shows "—" | `9e5cad2`, `b3aeee9` |
| E13 | Wrong PFUTP clauses hardcoded in dashboard JS (`circular→4(2)(b)`, `pump→4(2)(r)`) | ⚠️ **Partial** — Clause text removed from live alert rows and dossier UI (R3-B); `app/regulatory_reference.py` created with canonical registry; `sebi_report.py` uses registry for SAR exports only; mappings marked `mapping_unverified` (SEBI document not independently verified); live alerts show only statistical outlier disclaimer | `c5d20be` |
| E14 | Title "National Market Surveillance & Integrity Terminal"; meta "Institutional" | ✅ Fixed — title: "Market Anomaly Surveillance Dashboard"; meta: honest; sidebar: "Anomaly Detection Dashboard" | `c5d20be` |

---

## Phase 0 (build prompt) — Status

| Item | Status | Commit |
|---|---|---|
| Alert dedup crash on closed / >4h-old same-day alerts; `updated_score` never returned | ✅ | `670a5fa` |
| Watch-report HTML escaping (stored XSS) | ✅ | `670a5fa` |
| Scheduler scan off the event loop; DB session opened in the worker thread | ✅ | `670a5fa`, `c8bff91` |
| `event_date` migration: IST backfill, collision merge + audit log, unique index | ✅ | `b84255e` |
| Spoofing price impact from market prices (`market_prices`, own fills excluded); no market prices → `price_impact_pct=None`, condition and weight skipped, explanation says so | ✅ | `b9cab8e`, `b52af8b`, `b3aeee9` |
| Spoofing: overlapping sliding windows, one signal per episode | ✅ | `e81bd1a` |
| Spoofing: `order_ids` one per order | ✅ | `e81bd1a` |
| API: bind 127.0.0.1 (uvicorn default / `start_dashboard.bat`); CORS only `http://127.0.0.1` / `http://localhost` (any port); every POST/PATCH (+ evidence/audit GETs) requires `X-API-Key` = `SENTINEL_API_KEY`, 503 when unset | ✅ | `afda334`, `b3aeee9` |
| Full live scan is `POST /api/live/scan` (it writes alerts) | ✅ | `e20520a` |
| Pickle removed (pseudo-ML models dropped) | ✅ | `2a50e6c` |
| `graphify-out/` untracked + gitignored | ✅ | `9aeca74` |
| Debug scripts archived to `tools/archive/` (incl. `diag_symbol_repr.py`, `rerun_case_c2.py`) | ✅ | `9aeca74`, `b3aeee9` |
| MIT `LICENSE` | ✅ | `9aeca74` |
| README hand-typed test counts removed (badge + table); README points to this file | ✅ | `b3aeee9` |

---

## Phase 1 (build prompt) — Status

| Item | Status |
|---|---|
| Service layer `app/services/` (alerts, instruments, scan, live, audit, system, backtest, reports); routers are thin wrappers; services return schemas/dicts, raise `app.services.errors` (mapped to HTTP in `app/main.py`) | ✅ |
| HTTP-level API tests unchanged; unit tests that patched router internals now patch the service modules | ✅ |
| `BackgroundScheduler` (thread-based); `start_scheduler()` / `stop_scheduler()` / `scheduler_status()`; each job opens/closes its own session | ✅ |
| One scanner across processes: `scheduler_lock` lease (owner + heartbeat, TTL 2x interval); non-holders show "Scheduler running in another process" | ✅ |
| One scan at a time in-process: scan lock moved into `scan_service`, shared by API, desktop and scheduler | ✅ |
| SQLite `PRAGMA journal_mode=WAL` + `PRAGMA busy_timeout=5000` in one connect hook; `check_same_thread=False` | ✅ |
| `desktop/` skeleton: `python -m desktop`, 9-section sidebar with stub views, menus, Settings dialog (no secrets stored), dark QSS | ✅ |
| Status bar: LIVE/DEMO badge, Fyers state, last scan, real scheduler state + Start/Stop toggle, DB path; scheduler OFF by default ("Auto-start scheduler" setting, default off) | ✅ |
| Workers: QThreadPool; DB rows never cross threads (`ensure_detached` rejects ORM objects); failing worker → error dialog | ✅ |
| `requirements-desktop.txt` (PySide6, pyqtgraph, pytest-qt); desktop tests skip cleanly without PySide6 | ✅ |
| Spoofing without market data: explanation says "Severity capped: no market price data" (max score 0.80, never critical) | ✅ |

---

## Phase 2 (build prompt) — Status

| Item | Status |
|---|---|
| 2a Home, Alerts (table, detail, status change, draft SAR), Watchlist + Scan now, Fyers login dialog | ✅ |
| 2a follow-ups: draft SAR has no side effects; separate "Mark escalated to SEBI" (confirm + notes); API `?mark_escalated=false` default; DRAFT / PFUTP-unverified notice in text, .txt and .pdf | ✅ |
| Spoofing two-pointer sweep (equivalence-tested); 100k orders: detection 0.94 s, stress test 11.0 s (6.65 s is building the test's ORM objects) | ✅ |
| 2b Instruments, Detectors, Backtest, Sources, Audit, System; CSV export of every table (File → Export) | ✅ |
| 2c `tests/test_desktop_honesty.py` (phase6 + phase7 HTML rules ported to desktop strings) | ✅ |
| 2c PyInstaller `packaging/nirikshak.spec` + `build_desktop.bat`; build launches (offscreen, 20 s, DB/logs in %APPDATA%\Nirikshak, all tables created); 199.6 MB one-folder | ✅ |
| 2c parity checklist `docs/PARITY_CHECKLIST.md` | ✅ approved by owner 2026-11-28 |
| Status workflow enforced in the service layer + `alert_status_events` (closing outcome recorded) | ✅ |
| Optional alert sound (off by default) for new high/critical scan alerts | ✅ |
| Retire HTML dashboard (`dashboard/static/`, `console/`, `start_dashboard.bat`, static mounts; HTML honesty tests replaced by `test_desktop_honesty.py`) | ✅ |
| `python -m app.main` headless entry point (127.0.0.1) | ✅ |

---

## Architecture Phase A — Status

| Item | Status |
|---|---|
| `app/platform/ports.py`: EventBus, MarketStore, GraphStore, FeatureStore, ModelStore, JobRunner, Clock | ✅ |
| Laptop adapters (`app/platform/adapters/laptop/`): in-process bus, DuckDB+Parquet market store, SQLite graph/feature/model stores (JSON), thread-pool runner | ✅ |
| Cluster stubs (`app/platform/adapters/cluster/`) raise `NotImplementedError("cluster adapter: see docs/ARCHITECTURE_CLUSTER.md ...")` | ✅ |
| `config/profiles/laptop.yaml`, `cluster.yaml`; `NIRIKSHAK_PROFILE` (default laptop) | ✅ |
| `duckdb==1.1.3`, `pyarrow==17.0.0` (+ explicit PyYAML) in requirements.txt | ✅ |
| Bhavcopy: legacy (≤ 2024-07-05) and UDiFF (≥ 2024-07-08) → one schema; URL templates in `config/nse_sources.yaml`, verified 2026-11-28 by real downloads; tests use trimmed recorded files | ✅ |
| Delivery-file URL (`sec_deliverypos_*.dat`) | ⏸ not re-verified (Phase B) |

---

## Architecture Phase B — Status

| Item | Status |
|---|---|
| Sources (URLs in `config/nse_sources.yaml`, each verified by a real request 2026-11-28): CM bhavcopy, F&O UDiFF bhavcopy, delivery % (`sec_bhavdata_full`), bulk deals, block deals, price-band changes, ASM list, GSM list, corporate announcements | ✅ |
| Written through `MarketStore` to Parquet partitioned by date | ✅ |
| Polite fetching: raw-file cache (never re-downloaded), ≥ 1.5 s between requests per host, retries via `resilience.py`, refusal → marked unavailable, never bypassed | ✅ |
| `python -m app.ingest.backfill --from … --to today` — resumable, idempotent (byte-identical Parquet on re-run, tested) | ✅ |
| L0 gate `app/ingest/quality.py` (calendar, non-empty, row count vs 20-day median, unique keys, prices > 0); results per date and source; failed day not stored, excluded from learning | ✅ |
| Desktop Sources view: per-source freshness, gate status, row counts | ✅ |
| Real one-day run (2026-11-27) through the CLI: all 9 sources stored and passed (after keying ASM by ISIN) | ✅ measured once |
| Bulk/block deal history; ASM/GSM history | ❌ not available from NSE (historical API returned 503; lists are current-only) — builds up from daily runs |
| F&O before 2024-07-08 (legacy F&O format) | ❌ not ingested |
| NSE holiday list | ✅ downloaded from nseindia.com `holiday-master` (current year only: 2026 = 20 days), refreshed monthly; years without a list → missing-file weekdays flagged "possible holiday, unconfirmed" |

---

## Architecture Phase C — Status

| Item | Status |
|---|---|
| `app/nirikshak_ai/normality/`: baselines (robust EWMA + MAD, Huber-clipped), seasonality (config-driven calendar keys), peers (incremental k-medoids, from scratch), regime (online k-means), quarantine (1/(1+z²)) | ✅ NumPy only (enforced by test) |
| `update` + JSON `state_dict` / `load_state_dict` on every model; fixed seeds | ✅ |
| `residuals` table (MarketStore): per instrument per day each feature's value, baseline, scale, z vs own baseline, z vs peers, regime, calendar key | ✅ |
| Only days that passed the L0 gate are learned; state saved as a ModelStore JSON version per run | ✅ |
| Desktop **Normality Explorer**: price / volume / delivery % with baseline ± 2-scale bands, peer group, today's residuals, "Learn new days" | ✅ |
| Acceptance (synthetic): market-wide shock → raw return z median 5.3, peer residual median 0.40 (re-measured after the Phase D scale fixes) | ✅ |
| Acceptance (synthetic): slow pump, log-volume peer z after 80 days 8.7 with quarantine vs 0.84 without (re-measured in Phase D) | ✅ |
| Acceptance: same input → identical JSON state; save/load mid-run continues identically | ✅ |
| Measured: 2,500 synthetic instruments × 120 days: 51 ms/day mean, 494 ms max (re-cluster days); state 4.2 MB JSON | ✅ measured once |
| Expiry weekday change (Thu → Tue from 2025-09-01) in `config/calendar.yaml` | ✅ verified by owner (SEBI/HO/MRD/TPD-1/P/CIR/2025/76, NSE circular 17 Jun 2025); holiday expiry → previous trading day (tested on 2026-03-31, 2026-11-24) |
| Sector peers: supported as an input, no sector source wired yet | ⏸ |

---

## Architecture Phase D — Status

| Item | Status |
|---|---|
| Volume–delivery divergence (`app/detection/volume_delivery_divergence.py`) | ✅ |
| Bulk/block-deal round trip (`bulk_deal_roundtrip.py`) | ✅ |
| Pump lifecycle state machine (`pump_lifecycle.py`), state per instrument across days in the KB (ModelStore `pump_lifecycle`), alert on entering markup with state + day count | ✅ |
| Circuit-hit streaks vs peers (`circuit_streaks.py`) | ✅ |
| Pre-announcement abnormal returns (`pre_announcement.py`, reuses `event_study.py`) | ✅ |
| Each: `_normal` / `_trigger` synthetic fixture in `demo/sample_data/` (`demo/generate_public_detector_samples.py`), registry entries (UNVALIDATED_HEURISTIC), plain-English explanations | ✅ |
| Noise test (300 synthetic non-manipulated instruments × 150 days, all 5 detectors): **4.3 %** flagged (budget ≤ 5 %) | ✅ close to the budget |
| Derivatives detectors on L1 baselines | ➕ opt-in helper `l1_basis_threshold()` only; live scans unchanged (needs owner approval); OI/pinning have no L1 features yet |
| Service `run_public_detectors(platform, day)` | ✅ returns signals; creates no alerts (daily case list is Phase F) |
| Severity of public-data signals | capped at "high" (EOD data can't confirm manipulation) |

---

## Architecture Phase E — Status

| Item | Status |
|---|---|
| `app/nirikshak_ai/anomaly/half_space_trees.py`: streaming Half-Space Trees (NumPy, from scratch), JSON state | ✅ |
| `mahalanobis.py`: peer-group EW shrinkage covariance, Wilson–Hilferty z (no SciPy), JSON state | ✅ |
| `deep/autoencoder.py` behind `ENABLE_DEEP` (default off), only place PyTorch is allowed; tests `@pytest.mark.deep` | ✅ code; ⏸ untested here (PyTorch not installed → test skipped) |
| Per-feature attribution stored with every score (`anomaly` dataset: `attr_<feature>`, `top_features`) | ✅ |
| Acceptance: streaming HST on injected outliers (synthetic): **AUC 0.890** (> 0.85), updates without retraining (tree structure unchanged, masses roll) | ✅ |
| Acceptance: test-only cross-check with scikit-learn IsolationForest (synthetic, static): rank correlation 0.79; AUC HST 0.926 vs IsolationForest 0.999 | ✅ agrees; IsolationForest is better on static data |

---

## Architecture Phase F — Status

| Item | Status |
|---|---|
| `app/nirikshak_ai/daily_loop.py`: Part 3 — ingest/L0 gate → score with champion (before learning) → challenger → evaluate → promote/keep → report | ✅ |
| Evaluate: a) synthetic injection benchmark recall@K (`benchmark.py`, 5 templates as EOD-feature proxies, seeded), b) verdict metrics (not applicable: < 30 verdicts, no verdict head yet), c) case volume ≤ 3× 20-day median, d) quiet-day false-alert rate (10 days), + challenger state must be finite | ✅ |
| KB events `daily_cycle_started`, `challenger_promoted`, `challenger_rejected`, `data_gate_failed` (ModelStore `kb_events`) | ✅ |
| Scheduler job (every 15 min, 18:30–23:00 IST Mon–Fri, once per day, waits for the CM file, runs at give-up) | ✅ (not run against a live evening) |
| Desktop: **Daily Briefing** (first screen on open, "Run daily cycle"), **Model Lab** (champion vs challenger over time) | ✅ |
| Learned baselines in live scans: shadow only, logged to `<data_dir>/shadow/basis_l1.jsonl`, summarised in Model Lab; default unchanged | ✅ (no live scan run in this phase) |
| Acceptance (synthetic, 60 instruments): 60-day replay with injected Clock completes; timing log per step | ✅ |
| Acceptance: corrupted challenger (∞ weights) rejected; scrambled-but-finite weights rejected by the checks; good challenger promoted | ✅ |
| Acceptance: same 60 days replayed twice → identical KB versions (and Model Lab metrics) | ✅ |
| Measured timing: 2,500 synthetic instruments, 25 cycles: 6–7 s per cycle (ingest excluded: no network) | ✅ well under the 15-min budget |
| Desktop exe rebuilt: 390 MB in Phase F → **305 MB** after the NumPy event study (SciPy/statsmodels excluded); launch check clean | ✅ |
| Daily cycle once per date across processes (`daily_cycle_runs` claim + scheduler lease), two-process test | ✅ |

---

## Test Suite Breakdown (1081 collected)

> Source: `.venv\Scripts\python -m pytest tests/ -q --tb=short` — 2026-12-04 22:17 IST  
> **1080 passed, 1 skipped, 12 warnings in 623.27s**  
> Per-file counts from `python -m pytest tests/ --collect-only -q`.

| Test file | Tests |
|---|---|
| `stress/test_concurrent_access.py` | 4 |
| `stress/test_database_failure.py` | 6 |
| `stress/test_detector_edge_cases.py` | 29 |
| `stress/test_ingestion_volume.py` | 3 |
| `stress/test_malformed_data.py` | 15 |
| `test_ai_phase3.py` | 9 |
| `test_ai_phase4.py` | 11 |
| `test_ai_phase5.py` | 7 |
| `test_ai_phase6.py` | 12 |
| `test_ai_phase7.py` | 1 |
| `test_alert_rate_noise.py` | 6 |
| `test_alerts_phase5.py` | 29 |
| `test_anomaly_phase_e.py` | 10 |
| `test_api_auth.py` | 40 |
| `test_audit_fixes_2026_12_04.py` | 27 |
| `test_benchmark_sizing.py` | 5 |
| `test_context_checks.py` | 11 |
| `test_daily_cycle_claim.py` | 3 |
| `test_daily_cycle_memory.py` | 1 |
| `test_daily_loop_phase_f.py` | 9 |
| `test_desktop_forecast.py` | 2 |
| `test_desktop_honesty.py` | 46 |
| `test_desktop_phase2a.py` | 19 |
| `test_desktop_phase2b.py` | 11 |
| `test_desktop_phase2c.py` | 14 |
| `test_desktop_presentation.py` | 3 |
| `test_desktop_skeleton.py` | 13 |
| `test_detection_phase2.py` | 19 |
| `test_detection_phase3.py` | 27 |
| `test_empirical_calibration.py` | 4 |
| `test_eod_daily_alerts.py` | 3 |
| `test_event_date_migration.py` | 5 |
| `test_event_study_numpy.py` | 13 |
| `test_fingerprints.py` | 23 |
| `test_fo_gate.py` | 5 |
| `test_forecast.py` | 8 |
| `test_fusion_phase_g.py` | 5 |
| `test_harm_estimation.py` | 29 |
| `test_holidays.py` | 5 |
| `test_hook_ci.py` | 4 |
| `test_ingest_phase1.py` | 30 |
| `test_ingest_phase_b.py` | 18 |
| `test_init_db_tables.py` | 1 |
| `test_legacy_import.py` | 6 |
| `test_live_findings_2026_11_30.py` | 10 |
| `test_missing_not_zero.py` | 4 |
| `test_ml_phase4.py` | 21 |
| `test_near_miss_eod.py` | 8 |
| `test_network.py` | 16 |
| `test_no_pickle_models.py` | 3 |
| `test_normality_phase_c.py` | 11 |
| `test_normality_service.py` | 6 |
| `test_phase1_detection.py` | 19 |
| `test_phase3_derivative_detectors.py` | 18 |
| `test_phase4_provenance.py` | 23 |
| `test_phase5_reports.py` | 26 |
| `test_phase7_requirements.py` | 58 |
| `test_phase8_backtest.py` | 4 |
| `test_phase_h.py` | 5 |
| `test_platform_phase_a.py` | 17 |
| `test_presentation.py` | 5 |
| `test_public_detectors_phase_d.py` | 10 |
| `test_r3b_no_pfutp_in_api.py` | 2 |
| `test_repo_cleanliness.py` | 1 |
| `test_resilience.py` | 45 |
| `test_review_fixes.py` | 8 |
| `test_sar_endpoint.py` | 1 |
| `test_scheduler_lease.py` | 11 |
| `test_security_pii.py` | 37 |
| `test_security_secrets.py` | 3 |
| `test_server_autostart.py` | 10 |
| `test_session_dates_ist.py` | 11 |
| `test_specialist_cusum.py` | 6 |
| `test_spoofing_price_impact.py` | 20 |
| `test_spoofing_sweep_equivalence.py` | 51 |
| `test_spoofing_windows.py` | 4 |
| `test_status_workflow.py` | 26 |
| `test_t3_replay.py` | 1 |
| `test_theme_tokens.py` | 3 |
| `test_ui_redesign_part1.py` | 5 |
| `test_ui_redesign_part2.py` | 21 |

**4 deselected** = tests marked `live` (need network / Fyers credentials; excluded by `addopts = -m "not live"`)  
**1 skipped** = `fyers_apiv3` import check (broker SDK is optional, requirements-brokers.txt)  
**5 warnings** = third-party deprecations only: Starlette `import multipart` / anyio alias, Pydantic class-based `Config`, pytest-asyncio loop scope

---

## Unverified Items (require live Fyers token + market hours)

| Item | Why unverified |
|---|---|
| Live detection pipeline (`POST /api/live/scan`) on real data | Requires Fyers token + market hours |
| Actual alert rate on real Fyers OHLCV history | Requires token; `phase8_calibration.json` uses synthetic data |
| `fyers_auth.py` token refresh + write to `~/.sentinel/fyers_token.json` | Requires real Fyers credentials |
| Rate-limit handling (0.25s sleep between history calls) | Requires Fyers API access |

---

## Security — E1 Credential Rewrite (Requires User Action)

> **Status: PENDING USER ACTION**

The old Fyers app secret appears in git history in commits `720b9ad`, `6f68912`, `93f727e`.  
The secret has been **rotated** (user confirmed). Commands to purge history are in  
[`docs/SECURITY_HISTORY_REWRITE.md`](docs/SECURITY_HISTORY_REWRITE.md) — with placeholders only, no real value.

**Steps (must be run by the repository owner):**
1. Create `_secrets_to_purge.txt` on Desktop with actual old values (see SECURITY_HISTORY_REWRITE.md)
2. `git filter-repo --replace-text "$env:USERPROFILE\Desktop\_secrets_to_purge.txt" --force`
3. Verify: `git log --all --oneline -S "<OLD_SECRET>" --source` returns empty
4. `git push origin --force --all`
5. Delete purge file; notify all collaborators to re-clone

Until step 4 is done, the git history on GitHub still contains the old (now-revoked) secret.

---

## Honest Capability Statement

NIRIKSHAK is a **rule-based anomaly detection tool** using daily OHLCV data from the Fyers broker API.

**What it does:**
- Flags unusual price returns (z-score), volume spikes, thin-volume price moves,
  3-day momentum reversals, and sustained volume runs in NSE/BSE equities
- Runs derivatives detectors (OI concentration, OI–IV decoupling, option pinning, basis distortion) on Fyers option-chain and futures data
- Deduplicates alerts per `(instrument, pattern_type, event_date)` with race-condition safety
- Scores with rules only: `score_method="rule_only"`, `ml_anomaly_score=None` (no ML model today)

**What it cannot do:**
- Access market-wide order books (unavailable via broker APIs)
- Detect circular trading, coordinated buying, or spoofing/layering on real data (these need account-level / order-lifecycle data; the code runs on synthetic order flow only)
- Produce calibrated manipulation probabilities (no confirmed ground truth labels)

**All thresholds** are `UNVALIDATED_HEURISTIC`. No SEBI case citation has been verified as the
quantitative source for any numeric threshold.

---

## Git History (Phases 0–2)

```
(phase-2c commit: see git log / docs/PROGRESS.md)
5c7bb69  phase-2b: Instruments, Detectors, Backtest, Sources, Audit, System + CSV export
550a30c  fix(2a): SAR draft no longer escalates; spoofing two-pointer sweep
cd874a3  phase-2a: Home, Alerts, Watchlist + Scan now, Fyers login (desktop)
0517354  fix: manual scan lease, first-launch DB import, server autostart flag
ab71b11  phase-1: service layer, threaded scheduler, desktop skeleton
80517da  docs: add build specs
b3aeee9  phase-0: align with build prompt; README rule-only ML section
2a50e6c  phase-0: remove pickled pseudo-ML models
9aeca74  chore: archive debug scripts, ignore graphify-out, add MIT LICENSE, fix badge
e81bd1a  fix(spoofing): overlapping sliding windows, one order id per order
e20520a  fix(api): make the full live scan POST /api/live/scan
afda334  feat(security): X-API-Key auth on state-changing and sensitive endpoints
b52af8b  fix(demo): give spoofing scenarios market trades from other participants
b9cab8e  fix(spoofing): measure price impact from other participants' trades
c8bff91  fix(scheduler): open the scan DB session inside the worker thread
b84255e  fix: backfill alert event_date in IST and merge collisions before unique index
670a5fa  fix: alert dedup on closed/old alerts, escape report HTML, run scan off event loop
```
