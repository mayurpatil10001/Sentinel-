# HTML dashboard → desktop app: parity checklist (Phase 2c)

Every feature of `dashboard/static/index.html` and `console/index.html` (a second front end over the same API; its extra views are listed in their own section) mapped to its PySide6 equivalent. Items marked **dropped** were fabricated or misleading in the HTML and are deliberately not ported. Items marked **decision** need your call.

**Approved by the owner on 2026-11-28; the HTML dashboard and console were removed afterwards** (they remain in git history). Decisions: optional alert sound (off by default, new high/critical scan alerts only; dossier chime dropped); no UTC clock; console status workflow enforced in the service layer, plus reopen and a closing outcome; removal scope as listed in decision 4.

Legend: ✅ ported · ➕ ported with a change · ❌ dropped (dishonest) · ❓ decision for you

## Global chrome

| HTML feature | Desktop | |
|---|---|---|
| Sidebar with 9 sections (home … system), hash navigation | Sidebar `QListWidget` + stacked views, same 9 sections | ✅ |
| Sidebar open-alert count badge | "Alerts (N)" — open + investigating, from the status refresh | ✅ |
| IST / UTC clocks, "NSE continuous session 09:15–15:30" | Status bar: IST clock + "NSE session open / closed" (holidays unknown, said in tooltip). No UTC clock | ➕ |
| Master search ⌕ (Enter: instrument → alert → alert search), "/" focuses it | Search box above the sidebar, same order, "/" shortcut | ✅ |
| Esc closes the dossier | Dialogs close with Esc (Qt default); detail panels are inline, not modal | ➕ |
| "↻ Refresh" button in header | Each screen has its own Refresh/Sync; Home/Alerts auto-refresh every 30 s | ➕ |
| "▶ Run Live Scan" in header | "Scan now" on Home and Watchlist (one shared action) | ✅ |
| Fyers account chip "Connected" + 30 s status poll | Status bar "Fyers: connected / not logged in" + Login/Re-authenticate button, 10 s status refresh | ✅ |
| Ticker: LAST SCAN (IST time, mode) | Status bar "Last scan: <IST time> (mode, status, duration)" | ✅ |
| Ticker: SCAN DURATION (from scan_runs) | Included in the status-bar last-scan text | ✅ |
| Ticker: CIRCUIT BREAKER NSE BHAVCOPY | Sources screen (every circuit) | ✅ |
| Ticker: FYERS LIVE | Status bar Fyers state | ✅ |
| Ticker: FP RATE not empirically measured | Home tile "False-positive rate: Not measured" | ✅ |
| Ticker: "CRYPTOGRAPHIC SEAL: SHA-256 APPEND-ONLY" | — nothing is sealed | ❌ |
| "🔇 Siren" audio toggle (chime when a dossier opens) | Not ported | ❓ |
| Auto-refresh: alerts/heatmap/scan status every 30 s, prices every 15 s | Home + Alerts every 30 s (only while visible); Watchlist quotes every 15 s (only while visible) | ✅ |
| API key prompt on 401 | Not needed: the desktop calls services directly, no HTTP | ➕ |
| — | LIVE / DEMO badge, scheduler state + Start/Stop, DB path, File → Settings/Export/Quit, Help → About/Limitations | new |

## Home (pane-home)

| HTML | Desktop | |
|---|---|---|
| Fyers session card: valid today / daily quick-connect (open login, paste code, activate) | Fyers state + "Login to Fyers…" → login dialog (system browser, paste redirect URL or code) | ✅ |
| Fyers real-time stream ribbon (15 scrips) | Watchlist → Fyers live quotes | ✅ |
| KPI: active alerts, N critical, pending | Tile "Open alerts" with counts per severity | ✅ |
| KPI: "Quantified Retail Harm at Risk ₹x Cr" (= 0.25 Cr × high/critical alerts) | — fabricated formula | ❌ |
| KPI: monitored universe | Tile "Monitored instruments" (real count) | ✅ |
| KPI: false-positive rate "Not measured" | Same tile | ✅ |
| Live detection results + ▶ Scan Now | Results table + Scan now (first 15 watchlist symbols, like the HTML) | ✅ |
| Detectors line "Volume Spike · Price Z-Score · …" | Detectors tile "3 of 6 on live data" + Detectors screen | ➕ |
| Sector-exposure heatmap (top 24 by latest score) | "Highest-scoring instruments" table (same data, top 24) | ➕ |
| Scan execution telemetry (recent scan_runs) | Scan-run history chart (pyqtgraph) + System → scan runs table | ➕ |
| Priority triage stream (critical/high/medium, click → dossier) | Priority alerts table, double-click → Alerts with that alert selected | ✅ |
| "Surveillance Architecture Note … SHA-256 sealed … evidentiary standards for prosecution" | — false claims | ❌ |

## Watchlist (pane-watchlist)

| HTML | Desktop | |
|---|---|---|
| Fyers live stream table: scrip, LTP, change %, prev close, bid, ask, status; refresh | Same columns + volume; placeholder rows (with reason) when Fyers is unavailable | ✅ |
| Monitored securities table: symbol, exchange, asset class, underlying, 30D volume, turnover, status, active signals, "Forensics" | Same + "In scan watchlist" column; row → Instruments detail via search/Instruments screen | ✅ |
| Filters: search, surveillance state, asset class | Same three filters | ✅ |
| "Monitored Securities (33 Instruments)" hardcoded count | Counts come from data | ➕ |

## Alerts (pane-alerts + dossier)

| HTML | Desktop | |
|---|---|---|
| Filters: query, pattern (6 engines), severity, lifecycle status; Sync | Same; pattern list built from the data | ✅ |
| Columns: scrip (+SAMPLE DATA badge), pattern (+N× re-detected), "PFUTP Category" (statistical-outlier text), severity, Rule Score (+ "—" ML), accounts, status, window/event date | Same columns; "PFUTP Category" renamed "Assessment" (same outlier text) and moved last | ➕ |
| Dossier → Case overview: severity/status, Combined Rule Score "—", Rule Score, regulatory note, explanation | Detail panel → Summary: same content | ✅ |
| Dossier → Pattern forensics (a.evidence table — field never existed — + raw JSON) | Detail → Raw record (the full alert as JSON) | ➕ |
| Dossier → Retail Harm (= score × ₹3,50,000) | — fabricated number | ❌ |
| Dossier → Order-level evidence (with fake fallback values, "SHA-256 Tamper-Sealed") | Detail → Evidence log, loaded on request (each load is audited), real rows only, no seal claim | ➕ |
| Dossier → Official SEBI SAR: generate (escalated the alert), copy, "Download" (only showed a popup) | "Generate draft SAR" (no side effects) → view, copy, save .txt / .pdf with the DRAFT / unverified notice | ➕ |
| Status buttons: Mark under investigation, Close (false positive); notes hardcoded "Officer SO-412" | Same buttons + notes field (no fake officer); separate "Mark escalated to SEBI…" with confirmation + notes | ➕ |
| "cryptographically logged in the tamper-evident audit trail" | — not true | ❌ |
| Chime on dossier open (if Siren on) | see Siren ❓ | ❓ |

## Instruments (pane-instruments + scrip dossier)

| HTML | Desktop | |
|---|---|---|
| Table: symbol, exchange, asset type, underlying, 30D volume, "Avg Order Value" (= avg_order_size shown as ₹), turnover, state | Same, but average order size shown in **shares** (it is a quantity) | ➕ |
| Scrip dossier: segment, state, 30-day baselines | Detail panel: same + the instrument's alerts (double-click opens) | ✅ |
| "High-frequency tick logs archived with SHA-256 seals" | — not true | ❌ |

## Detectors (pane-detectors)

| HTML | Desktop | |
|---|---|---|
| Honesty disclosure (UNVALIDATED_HEURISTIC, no order-level data, outliers only, FP not measured) | Same banner | ✅ |
| 6 detector cards: name, description, thresholds, label, "NC Tested (0% FP)" / "Synthetic Tested" tag | Table: detector, data (live / live near expiry / synthetic only), description, validated, negative-control tested, threshold status; detail: thresholds, data note, NC note, backtest verdict | ➕ |
| — | Threshold registry table (value, basis, citation, notes) | new |
| "⚡ Test Detector Live" ("live forensic simulation") — actually ran spoofing on the first instrument's stored orders and wrote alerts | "Run spoofing detector on stored orders…": instrument picker, says it uses stored (synthetic) orders and saves alerts, asks first | ➕ |

## Backtest (pane-backtest)

| HTML | Desktop | |
|---|---|---|
| Reload case catalog | Reload results | ✅ |
| Tiles: negative-control days, empirical FP "Not measured", cataloged SEBI cases | Tiles: cases, untestable, testable/partially, negative-control days (with flag rate, labelled "not a validated FP rate") | ✅ |
| Tile "Methodology Standard 100% Honest / Zero False Claims" | — self-certification | ❌ |
| Case cards: case id, order, verdict, alleged scheme, conclusion, period, log file | Cases table + full finding (conclusion, what was wrong, inapplicable detectors, integrity note, log) | ✅ |
| — | Negative controls per symbol; REPORT.md sections | new |
| References incl. "SEBI PFUTP Regulations 2003 — Reg. 3 & Reg. 4(2)(a)(b)" | Academic references kept (verbatim); the PFUTP clause line removed (clause text only in SAR exports) | ➕ |

## Sources (pane-sources)

| HTML | Desktop | |
|---|---|---|
| Source cards: name, circuit state, description, failures/threshold, cooldown | Table with the same + last successful fetch + health; overall-health tile | ✅ |
| "Resilience: exponential backoff with local parquet cache" on every card | — not true for every source | ❌ |

## Audit (pane-audit)

| HTML | Desktop | |
|---|---|---|
| Table: timestamp, officer, action, evidence ID, mandate, "✓ SHA-256 Validated" (the JS read fields that do not exist) | Real fields: accessed at, accessed by, alert, record count, raw/hashed IDs, source IP; alert-ID filter | ➕ |
| "Cryptographic … immutable … legal admissibility under Indian Evidence Act" | Plain description of what is recorded | ❌ |

## System (pane-system)

| HTML | Desktop | |
|---|---|---|
| Test-suite telemetry (with "273 passed", 125.62 s fallbacks) | Last recorded run only, marked "may be older than the code; see docs/STATUS.md"; "none recorded" otherwise | ➕ |
| "0% thread deadlock", "Zero leakage", "Aadhaar redaction", "6 of 6 engines online" | — not measured / false | ❌ |
| — | Database stats (row counts, size, journal mode), scheduler start/stop, recent scan runs | new |

## Console (`console/index.html`) — views not in the dashboard

| Console | Desktop | |
|---|---|---|
| Surveillance Queue, Instruments, Detectors, Backtest, Sources, Engineering Health | Alerts, Instruments, Detectors, Backtest, Sources, System (as above) | ✅ |
| Escalation Register (alerts with status = escalated) + SEBI draft preview | Alerts → Status filter "escalated" + "Generate draft SAR" | ➕ |
| Evidence Audit Trail ("rows are immutable; cannot be deleted through this interface") | Audit screen (no delete anywhere in the app) | ✅ |
| Case page: status workflow restricted to open → investigating/closed, investigating → escalated/closed, escalated → closed; **reason (≥ 20 chars) mandatory** for every change | Status buttons always available, notes optional; "Mark escalated" also from open | ❓ |

## Exports (spec Phase 2)

| Requirement | Desktop | |
|---|---|---|
| CSV export of any table | File → Export table as CSV… (Ctrl+E), every screen; as shown, raw values, "Sample data" column, formula guard | ✅ |
| SAR draft export to .docx or .pdf | .pdf and .txt (no .docx: would need python-docx; the spec allows either) | ✅ |

## Decisions for you

1. **Siren / audio alert.** The HTML played a chime when you opened a dossier (if the Siren toggle was on). Options: (a) drop it; (b) optional sound when a scan creates a new high/critical alert (setting, off by default).
2. **UTC clock.** The HTML showed IST and UTC; the desktop shows IST only (scan times are stored in UTC and shown converted). Add UTC?
3. **Status workflow (console).** Enforce the console's transitions and a mandatory reason (≥ 20 chars) in the desktop, and in the API (`PATCH /api/alerts/{id}/status` accepts any of the four statuses today)? Recommended: yes in the service layer, so both front ends follow it.
4. **Removal scope** once you confirm: delete `dashboard/static/`, `console/`, `start_dashboard.bat`, the `/dashboard` and `/console` static mounts, and replace `tests/test_phase6_frontend_honesty.py` + `tests/test_phase7_frontend_e13_e14.py` with `tests/test_desktop_honesty.py` (already in place). `dashboard/data/*.json` and `dashboard/scripts/` stay (the System screen reads them). The FastAPI app stays as the optional headless mode; I will add the `python -m app.main` entry point (binding 127.0.0.1) at that step — it does not exist yet.
