# Archive

One-off debug and patch scripts kept for history. Nothing in the app, tests or
backtest imports them, and they are not maintained: they may not run against
the current code.

| File | What it was |
|---|---|
| `scripts/debug_detection.py`, `scripts/debug2.py` | Ad-hoc threshold debugging against live Fyers data |
| `scripts/patch_dashboard_detection.py` | One-time patch applied to the old HTML dashboard |
| `backtest/DIAGNOSTIC_before_rerun.py` | Pre-rerun connectivity check for the Phase 2 pump-dump backtest |
| `backtest/diag_symbol_repr.py` | One-off check of how symbols appear in bhavcopy files |
| `backtest/rerun_case_c2.py` | One-off rerun of backtest case C2 |
