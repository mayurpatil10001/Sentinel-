# NIRIKSHAK: AIML-Powered Financial Market Surveillance and Manipulation Detection System
## Project Status

> **Generated:** 2026-11-28 02:38 IST (Phase 0 complete, aligned with NIRIKSHAK_BUILD_PROMPT.md)  
> **Method:** Numbers copied from a real `pytest` run. No value typed by hand.  
> **Suite command:** `python -m pytest tests/ -q --tb=short`  
> **Result (last run):** `576 passed, 4 deselected, 4 warnings in 194.12s (0:03:14)`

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
| E4 | Full suite not 471 green; collection errors without broker SDK | ✅ Fixed — broker-SDK tests marked/skipped; suite now **576 passed** | `cdde3f0` |
| E5 | `test_concurrent_same_window_detection_produces_one_alert` fails 5/6 runs | ✅ Fixed — passes 50/50 consecutive runs | `cdde3f0` |
| E6 | UNIQUE constraint on `(instrument_id, pattern_type, event_date)` bypassed when `event_date=NULL` | ✅ Fixed — `event_date NOT NULL`, `create_or_update_alert()` enforced everywhere. Phase 0: same-day re-fire no longer crashes (`670a5fa`); old DBs backfilled with IST dates, collisions merged and audited, unique index ensured (`b84255e`) | `cdde3f0`, `670a5fa`, `b84255e` |
| E7 | `pytest` modifies tracked files (`guard_audit.log`, `phase8_calibration.json`) | ✅ Fixed — audit log → `runtime/`; calibration JSON gitignored; cleanliness test added | `543c54e` |
| E8 | `phase8_calibration.json` evaluated ZERO symbol-days (1 symbol, 5 bars, `insufficient_bars`) | ⚠️ **Partial** — "Backtest runs with synthetic mock data only (1,200 symbol-days evaluated = 15 symbols × 80 evaluable sessions; 90 total bars − 10 MIN_HISTORY_DAYS baseline). Synthetic replay says nothing about real-market alert rates. Real Fyers backtest requires a valid token during market hours. NOT counted as fixed per R3-D." | `870a463` |
| E9 | 55/300 synthetic noise series triggered alerts (18.3%); 51 from `price_anomaly` | ⚠️ **Partial** — noise rate: **4.3%** (G1: Student-t df=4, seed 7+i) / **0.3%** (G2: Gaussian, seed 42+i). Both meet ≤5% budget. Real-data FP rate unverified (E8 still open). Sensitivity grid in `docs/SENSITIVITY_GRID.md`. | `870a463` |
| E10 | Isolation Forest trained on detector output scores, not raw OHLCV — cannot flag sessions rules missed | ✅ **Resolved: models removed; replaced by Nirikshak AI (build prompt Phases 3–7).** The serialized Isolation Forest, its metadata, and its training script are deleted. `OHLCVScorer.score()` returns `(None, "rule_only")`; alerts carry `ml_anomaly_score=None`. `git grep -n pickle -- app` returns nothing (tested). | phase-0: remove pickled pseudo-ML models |
| E11 | Stage-2 classifier had label leakage; "calibrated probability" meaningless | ✅ **Resolved: models removed; replaced by Nirikshak AI (build prompt Phases 3–7).** `manipulation_classifier.py` and `train_classifier.py` deleted. | phase-0: remove pickled pseudo-ML models |
| E12 | UI column labelled "ML Confidence", showing `a.score` even on heuristic-only | ✅ Fixed — column renamed to **Rule Score** / **Combined Rule Score**; with no ML model, the ML/combined value now shows "—" | `9e5cad2`, phase-0 commit |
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
| Spoofing price impact from market prices (`market_prices`, own fills excluded); no market prices → `price_impact_pct=None`, condition and weight skipped, explanation says so | ✅ | `b9cab8e`, `b52af8b`, phase-0 commit |
| Spoofing: overlapping sliding windows, one signal per episode | ✅ | `e81bd1a` |
| Spoofing: `order_ids` one per order | ✅ | `e81bd1a` |
| API: bind 127.0.0.1 (uvicorn default / `start_dashboard.bat`); CORS only `http://127.0.0.1` / `http://localhost` (any port); every POST/PATCH (+ evidence/audit GETs) requires `X-API-Key` = `SENTINEL_API_KEY`, 503 when unset | ✅ | `afda334`, phase-0 commit |
| Full live scan is `POST /api/live/scan` (it writes alerts) | ✅ | `e20520a` |
| Pickle removed (pseudo-ML models dropped) | ✅ | phase-0: remove pickled pseudo-ML models |
| `graphify-out/` untracked + gitignored | ✅ | `9aeca74` |
| Debug scripts archived to `tools/archive/` (incl. `diag_symbol_repr.py`, `rerun_case_c2.py`) | ✅ | `9aeca74`, phase-0 commit |
| MIT `LICENSE` | ✅ | `9aeca74` |
| README hand-typed test counts removed (badge + table); README points to this file | ✅ | phase-0 commit |

---

## Test Suite Breakdown (576 total)

> Source: `python -m pytest tests/ -q --tb=short` — 2026-11-28 02:38 IST  
> **576 passed, 4 deselected, 4 warnings in 194.12s**  
> Per-file counts from `python -m pytest tests/ --collect-only -q`.

| Test file | Tests |
|---|---|
| `stress/test_concurrent_access.py` | 4 |
| `stress/test_database_failure.py` | 6 |
| `stress/test_detector_edge_cases.py` | 29 |
| `stress/test_ingestion_volume.py` | 3 |
| `stress/test_malformed_data.py` | 15 |
| `test_alert_rate_noise.py` | 6 |
| `test_alerts_phase5.py` | 29 |
| `test_api_auth.py` | 40 |
| `test_detection_phase2.py` | 19 |
| `test_detection_phase3.py` | 27 |
| `test_event_date_migration.py` | 5 |
| `test_harm_estimation.py` | 29 |
| `test_hook_ci.py` | 4 |
| `test_ingest_phase1.py` | 30 |
| `test_ml_phase4.py` | 21 |
| `test_no_pickle_models.py` | 3 |
| `test_phase1_detection.py` | 19 |
| `test_phase3_derivative_detectors.py` | 19 |
| `test_phase4_provenance.py` | 24 |
| `test_phase5_reports.py` | 26 |
| `test_phase6_frontend_honesty.py` | 15 |
| `test_phase7_frontend_e13_e14.py` | 22 |
| `test_phase7_requirements.py` | 59 |
| `test_phase8_backtest.py` | 4 |
| `test_r3b_no_pfutp_in_api.py` | 2 |
| `test_repo_cleanliness.py` | 1 |
| `test_resilience.py` | 45 |
| `test_review_fixes.py` | 7 |
| `test_security_pii.py` | 37 |
| `test_security_secrets.py` | 3 |
| `test_spoofing_price_impact.py` | 19 |
| `test_spoofing_windows.py` | 4 |

**4 deselected** = tests marked `live` (need network / Fyers credentials; excluded by `addopts = -m "not live"`)  
**4 warnings** = third-party deprecations only: Starlette `import multipart`, Pydantic class-based `Config`, pytest-asyncio loop scope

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

## Git History (Phase 0)

```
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
