# Graph Report - Sentinel  (2026-11-27)

## Corpus Check
- 165 files · ~178,103 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 10 file(s) not represented in the graph (top: .log 4, .example 1, (none) 1)

## Summary
- 2307 nodes · 5157 edges · 119 communities (63 shown, 56 thin omitted)
- Extraction: 93% EXTRACTED · 7% INFERRED · 0% AMBIGUOUS · INFERRED: 338 edges (avg confidence: 0.92)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Ingest Error Types
- Bhavcopy Ingest Tests
- Backtest & Bulk Deals
- Circular Trading Detector
- Live Detection API
- Watch Reports & Models
- Scan Scheduler
- Alert Lifecycle Manager
- OI Manipulation Detector
- SEBI SAR Drafting
- Basis Distortion Detector
- Frontend Honesty Tests
- Fyers OAuth Flow
- Broker Order Stream
- Alerts REST API
- Threshold Registry & Worker
- OHLCV Rule Scorer
- Requirements Checks
- Manipulation Scorer
- Data Retention Purge
- Alert Model & DB Failure
- Option Pinning Detector
- Account ID Hashing
- Fyers Market Adapter
- Synthetic Orderflow Generator
- Coordinated Pump Detector
- Stage-2 Classifier
- OHLCV Session Tests
- Spoofing Detector
- NSE Option Chain Ingest
- Harm Estimation Guards
- Feature Extraction Tests
- Circuit Breaker
- Fyers Detector Adapters
- Detector Edge Cases
- Event Study Engine
- Watchlist Sample Data
- Fyers Chain Parsing
- Option Chain Edge Cases
- Live Market API
- Per-Trade Harm
- Evidence Access Audit API
- Watch Report JSON Tests
- Evidence Access Log
- PAN Masking
- Detector Sample Generator
- Volume Spike Detector
- Noise Alert-Rate Tests
- Evidence Log Builder
- Price Z-Score Detector
- Engineering Health
- Ingestion Volume Stress
- Dependency Presence Tests
- Isolation Forest Training
- Retryable HTTP Status
- Stakeholder Demo Builder
- Synthetic Price Fixtures
- Title Honesty Tests (E14)
- Instruments API
- Signal Bundle
- Known-Answer CAR Tests
- Malformed OI Data
- PFUTP Clause Tests (E13)
- Rule Score Label Tests (E12)
- Backtest Results API
- Harm Report Formatting
- Concurrent Alert Inserts
- Explanation Wording Tests
- Feature Vectors
- KIL-2019 Diagnostic
- Frontend E13/E14 Fixtures
- Watch Report Builder
- Market Model OLS Tests
- Pre-commit Hook CI
- Secret Scan Tests
- Detector Status API
- Backtest Runner Tests
- System Info API
- Pump-Dump Diagnostic
- Test Session Fixtures
- Per-Date Alert Rows
- Regulatory Reference Registry
- Harm Guard Case Tests
- Harm Instrument Allow-list
- Bhavcopy URL Builder
- Watch Report HTML Tests
- Demo Data Firewall
- NSE Archive Session
- NSE Bulk Deal Session
- OI-IV Decoupling Tests
- Source Filter Tests
- System Mode Tests
- Registry Views
- Demo Exclusion Tests
- Provenance Field Tests
- No-PFUTP API Tests
- Include-Demo Flag Tests
- Sample Data Badge Tests
- WAL Concurrency Fixture
- Bar Date Helper
- install_hooks.sh

## God Nodes (most connected - your core abstractions)
1. `Instrument` - 92 edges
2. `Alert` - 71 edges
3. `Order` - 54 edges
4. `InstrumentType` - 52 edges
5. `OrderSide` - 38 edges
6. `detect_option_pinning()` - 37 edges
7. `get()` - 37 edges
8. `detect_basis_distortion()` - 36 edges
9. `detect_oi_concentration()` - 36 edges
10. `BhavcopyFetchError` - 36 edges

## Surprising Connections (you probably didn't know these)
- `get_live_quotes()` --uses--> `BrokerAuthError`  [INFERRED]
  app/api/live_market.py → data/ingest/errors.py
- `get_market_depth()` --uses--> `BrokerAuthError`  [INFERRED]
  app/api/live_market.py → data/ingest/errors.py
- `get_option_chain()` --uses--> `BrokerAuthError`  [INFERRED]
  app/api/live_market.py → data/ingest/errors.py
- `get_history()` --uses--> `BrokerAuthError`  [INFERRED]
  app/api/live_market.py → data/ingest/errors.py
- `get_watchlist()` --uses--> `BrokerAuthError`  [INFERRED]
  app/api/live_market.py → data/ingest/errors.py

## Import Cycles
- None detected.

## Communities (119 total, 56 thin omitted)

### Community 0 - "Ingest Error Types"
Cohesion: 0.04
Nodes (25): BhavcopyFetchError, BhavcopyParseError, BulkDealFetchError, BulkDealParseError, CircuitBreakerOpenError, IngestError, MaxRetriesExceededError, OptionChainParseError (+17 more)

### Community 1 - "Bhavcopy Ingest Tests"
Cohesion: 0.07
Nodes (36): _bhavcopy_url(), _delivery_url(), fetch_bhavcopy(), get_last_trading_day(), fetch_bulk_deals(), fetch_option_chain(), _make_bhavcopy_zip(), _make_bulk_deal_csv() (+28 more)

### Community 2 - "Backtest & Bulk Deals"
Cohesion: 0.05
Nodes (24): CaseResult, compute_daily_anomalies(), DailyAnomalyResult, run_case(), _business_days(), pull_bhavcopy_for_symbol(), pull_for_case(), pull_negative_controls() (+16 more)

### Community 3 - "Circular Trading Detector"
Cohesion: 0.06
Nodes (14): Trade, _build_trade_graph(), CircularTradingSignal, detect_circular_trading(), run_circular_trading_detection(), _severity_from_score(), run_circular_trading(), make_trade_with_accounts() (+6 more)

### Community 4 - "Live Detection API"
Cohesion: 0.06
Nodes (19): _event_window(), _finish_scan(), _get_adapter(), heatmap(), _persist_or_update(), run_scan(), _run_scan(), scan_runs() (+11 more)

### Community 5 - "Watch Reports & Models"
Cohesion: 0.08
Nodes (23): Instrument, InstrumentType, get_db(), init_db(), _safe_migrate_columns(), purge_cli_main(), main(), main() (+15 more)

### Community 6 - "Scan Scheduler"
Cohesion: 0.05
Nodes (10): _do_scan(), _is_eod(), _is_market_open(), _now_ist(), scheduled_scan(), start_scheduler(), _write_skipped_run(), _ist() (+2 more)

### Community 7 - "Alert Lifecycle Manager"
Cohesion: 0.07
Nodes (9): create_or_update_alert(), _derive_event_date(), escalate_alert(), _escalation_tier(), find_existing_open_alert(), db(), instrument(), TestAlertManager (+1 more)

### Community 8 - "OI Manipulation Detector"
Cohesion: 0.07
Nodes (10): detect_oi_concentration(), detect_oi_iv_decoupling(), OIConcentrationSignal, OIIVDecouplingSignal, OIVelocitySignal, _severity(), _make_chain(), _make_concentrated_chain() (+2 more)

### Community 9 - "SEBI SAR Drafting"
Cohesion: 0.08
Nodes (7): _build_limitations(), _build_recommended_action(), format_sar_as_text(), generate_draft_sar(), _get_regulation_text(), SEBIDraftSAR, TestSEBISARGenerator

### Community 10 - "Basis Distortion Detector"
Cohesion: 0.07
Nodes (7): BasisDistortionSignal, detect_basis_distortion(), _severity(), TestBasisDistortionEdgeCases, TestMalformedBasisInputs, TestBasisDistortion, TestBasisDistortion

### Community 11 - "Frontend Honesty Tests"
Cohesion: 0.05
Nodes (8): html_text(), TestAutoRefreshPresent, TestNoBrokerIdHardcoded, TestNoFabricatedNumbers, TestNoFalseAuthorityPhrases, TestNoHardcodedCapabilityOverclaims, TestSampleDataBadge, TestScanDurationFromAPI

### Community 12 - "Fyers OAuth Flow"
Cohesion: 0.08
Nodes (7): exchange_token(), generate_auth_url(), FyersAuthError, FyersAuthManager, _require_env(), main(), _test_connection()

### Community 13 - "Broker Order Stream"
Cohesion: 0.08
Nodes (9): _kite_order_to_event(), _kite_status_to_sentinel(), KiteOrderStream, _on_error(), _on_order_update(), _load_credentials(), OrderEvent, BrokerAuthError (+1 more)

### Community 14 - "Alerts REST API"
Cohesion: 0.10
Nodes (17): format_sar_as_dict(), _alert_to_out(), escalate_to_sebi(), get_alert(), list_alerts_filtered(), StatusUpdate, update_alert_status(), get_evidence_log() (+9 more)

### Community 15 - "Threshold Registry & Worker"
Cohesion: 0.11
Nodes (10): all_validated(), detect_momentum_reversal(), detect_oi_concentration(), detect_sustained_volume(), detect_thin_volume_pump(), _evaluate_session(), run_detection_for_symbol(), _sev() (+2 more)

### Community 16 - "OHLCV Rule Scorer"
Cohesion: 0.09
Nodes (7): invalidate_scorer(), OHLCVFeatureVector, OHLCVScorer, _bar_date(), collect_feature_vectors(), main(), print_stats()

### Community 17 - "Requirements Checks"
Cohesion: 0.06
Nodes (5): TestDetectorStatusAPI, _override(), TestRequirementsTxt, TestSystemModeAPI, TestThresholdRegistry

### Community 19 - "Data Retention Purge"
Cohesion: 0.11
Nodes (5): purge_expired_orders(), _make_alert(), _make_instrument(), _make_order(), TestPurgeExpiredOrders

### Community 20 - "Alert Model & DB Failure"
Cohesion: 0.11
Nodes (9): Alert, TestDuplicateAlertRaceCondition, detection_run(), db_session(), in_memory_db(), _make_alert_dict(), _make_instrument_row(), TestAlertAtomicity (+1 more)

### Community 21 - "Option Pinning Detector"
Cohesion: 0.11
Nodes (5): _compute_max_pain(), detect_option_pinning(), OptionPinningSignal, _severity(), TestOptionPinning

### Community 22 - "Account ID Hashing"
Cohesion: 0.09
Nodes (3): _get_salt(), hash_account_identifier(), TestHashAccountIdentifier

### Community 24 - "Synthetic Orderflow Generator"
Cohesion: 0.20
Nodes (20): OrderSide, OrderStatus, generate_demo_dataset(), generate_normal_noise(), inject_spoofing_pattern(), make_instrument(), _oid(), _id() (+12 more)

### Community 25 - "Coordinated Pump Detector"
Cohesion: 0.11
Nodes (6): CoordinatedPumpSignal, detect_coordinated_pump(), run_coordinated_pump_detection(), _severity_from_score(), _make_order(), TestCoordinatedPumpDetector

### Community 26 - "Stage-2 Classifier"
Cohesion: 0.11
Nodes (9): build_clf_features(), get_classifier(), invalidate_classifier(), ManipulationClassifier, build_feature_vector(), get_scorer(), backfill_existing_alerts(), _collect_feature_vectors() (+1 more)

### Community 27 - "OHLCV Session Tests"
Cohesion: 0.09
Nodes (8): _bar(), _normal_bars(), TestLookback3DaysAgo, TestLookbackLastSession, TestLookbackOutsideWindow, TestMomentumReversalCloseNotLTP, TestNoPartialSessionVolume, TestScanRunRow

### Community 28 - "Spoofing Detector"
Cohesion: 0.14
Nodes (8): detect_spoofing_for_account(), run_spoofing_detection(), _severity_from_score(), SpoofingSignal, _make_instrument(), _make_order(), _oid(), TestMalformedOrders

### Community 29 - "NSE Option Chain Ingest"
Cohesion: 0.10
Nodes (6): OptionChainFetchError, fetch_multiple_option_chains(), _NSESession, OptionChainPoller, _parse_option_chain_response(), TestOptionChainParser

### Community 30 - "Harm Estimation Guards"
Cohesion: 0.09
Nodes (5): _audit(), check_instrument_allowed(), HarmGuardRefusal, SyntheticScenario, TestGuards

### Community 31 - "Feature Extraction Tests"
Cohesion: 0.11
Nodes (3): extract_features(), TestFeatureExtraction, _zero_bundle()

### Community 33 - "Fyers Detector Adapters"
Cohesion: 0.14
Nodes (12): OptionChainSnapshot, _basis_distortion_to_dict(), _days_to_expiry(), _fyers_futures_symbol(), _load_prev_chain_snapshot(), _nearest_expiry(), _oi_concentration_to_dict(), _oi_iv_decoupling_to_dict() (+4 more)

### Community 34 - "Detector Edge Cases"
Cohesion: 0.14
Nodes (5): _make_instrument(), _make_order(), _oid(), TestCoordinatedPumpEdgeCases, TestSpoofingEdgeCases

### Community 35 - "Event Study Engine"
Cohesion: 0.15
Nodes (9): AbnormalReturnResult, CARResult, compute_abnormal_returns(), compute_car(), CounterfactualPricePath, fit_market_model(), MarketModelResult, reconstruct_counterfactual_price_path() (+1 more)

### Community 36 - "Watchlist Sample Data"
Cohesion: 0.23
Nodes (18): Order, _asset_info(), _clean_output(), _fired_output(), gen_kavitind(), make_order(), make_trade(), gen_niftyfut() (+10 more)

### Community 37 - "Fyers Chain Parsing"
Cohesion: 0.15
Nodes (7): _parse_fyers_chain(), _make_chain_response(), _make_db(), TestChainSnapshotStorage, TestOIConcentration, TestOptionPinningDTEGating, TestParseFyersChain

### Community 38 - "Option Chain Edge Cases"
Cohesion: 0.11
Nodes (3): _make_option_chain_df(), TestOIManipulationEdgeCases, TestOptionPinningEdgeCases

### Community 39 - "Live Market API"
Cohesion: 0.13
Nodes (10): get_history(), get_live_quotes(), get_live_status(), get_market_depth(), get_option_chain(), get_watchlist(), _require_connection(), TokenRequest (+2 more)

### Community 40 - "Per-Trade Harm"
Cohesion: 0.17
Nodes (4): compute_instrument_harm_report(), compute_per_trade_harm(), TradeRecord, TestTradeHarm

### Community 41 - "Evidence Access Audit API"
Cohesion: 0.12
Nodes (6): AccessLogEntryOut, Config, list_evidence_access(), lifespan(), _migrate_alert_event_dates(), stop_scheduler()

### Community 43 - "Evidence Access Log"
Cohesion: 0.14
Nodes (3): EvidenceAccessLog, log_evidence_access(), TestEvidenceAccessLog

### Community 44 - "PAN Masking"
Cohesion: 0.13
Nodes (3): is_valid_pan_format(), mask_pan(), TestMaskPan

### Community 45 - "Detector Sample Generator"
Cohesion: 0.17
Nodes (9): gen_uuid(), run_basis_distortion(), run_coordinated_pump(), run_oi_manipulation(), run_option_pinning(), run_spoofing(), make_order(), _save() (+1 more)

### Community 46 - "Volume Spike Detector"
Cohesion: 0.15
Nodes (3): detect_volume_spike(), TestExplanationTextHonesty, TestVolumeNotEvaluatedIntraday

### Community 47 - "Noise Alert-Rate Tests"
Cohesion: 0.14
Nodes (3): _make_bars_g1(), _make_bars_g2(), TestAlertRateNoise

### Community 48 - "Evidence Log Builder"
Cohesion: 0.15
Nodes (6): build_evidence_log(), EvidenceLog, EvidenceRow, gen_uuid(), db(), set_test_salt()

### Community 49 - "Price Z-Score Detector"
Cohesion: 0.13
Nodes (4): detect_price_zscore(), TestReturnConsistency, TestDetectionWorkerReturnConsistency, TestLookbackSessions

### Community 50 - "Engineering Health"
Cohesion: 0.16
Nodes (6): main(), parse_pytest_summary(), run(), _git_porcelain_set(), _only_tracked_modifications(), TestRepoCleanlinessAfterTests

### Community 51 - "Ingestion Volume Stress"
Cohesion: 0.19
Nodes (5): _generate_orders(), test_coordinated_pump_detection_100k_orders(), test_memory_does_not_grow_unbounded_across_windows(), test_spoofing_detection_100k_orders(), _timed_run()

### Community 55 - "Stakeholder Demo Builder"
Cohesion: 0.17
Nodes (4): _j(), js_str(), _j(), write_index()

### Community 56 - "Synthetic Price Fixtures"
Cohesion: 0.17
Nodes (4): _inject_abnormal_return(), _make_synthetic_prices(), _make_trading_dates(), _redirect_audit_log()

### Community 58 - "Instruments API"
Cohesion: 0.21
Nodes (7): get_instrument(), _instrument_to_out(), InstrumentDetailOut, InstrumentOut, Config, _last_alert_info(), list_instruments()

### Community 59 - "Signal Bundle"
Cohesion: 0.24
Nodes (9): SignalBundle, _FakeBasisSignal, _FakeCircularSignal, _FakeCircularSignalLow, _FakeOIConcentrationSignal, _FakeOIDecouplingSignal, _FakePinningSignal, _FakePumpSignal (+1 more)

### Community 64 - "Backtest Results API"
Cohesion: 0.22
Nodes (4): _extract_report_sections(), get_backtest_results(), _read_negative_controls(), _read_result_files()

### Community 65 - "Harm Report Formatting"
Cohesion: 0.17
Nodes (5): AccountHarmSummary, _find_counterfactual_for_date(), format_harm_report_text(), InstrumentHarmReport, TradeHarmEstimate

### Community 66 - "Concurrent Alert Inserts"
Cohesion: 0.21
Nodes (4): _insert_alert(), _make_instrument_row(), TestConcurrentAlertWrites, writer()

### Community 68 - "Feature Vectors"
Cohesion: 0.20
Nodes (4): _clip(), FeatureVector, AnomalyScore, _build_explanation()

### Community 69 - "KIL-2019 Diagnostic"
Cohesion: 0.21
Nodes (4): ISOFormatter, run_diagnostic(), _parse_bhavcopy_csv(), _parse_delivery_dat()

### Community 71 - "Watch Report Builder"
Cohesion: 0.22
Nodes (4): _build_watch_report(), get_watch_report(), get_watch_report_html(), _ist_today()

### Community 74 - "Secret Scan Tests"
Cohesion: 0.20
Nodes (4): _get_tracked_files(), test_hook_patterns_compile(), test_no_default_green_badge(), test_no_hardcoded_credentials()

### Community 77 - "System Info API"
Cohesion: 0.22
Nodes (3): get_data_sources(), get_engineering_health(), get_mode()

### Community 78 - "Pump-Dump Diagnostic"
Cohesion: 0.33
Nodes (4): check_connectivity(), _get_bhavcopy(), probe_symbol_in_bhavcopy(), run()

### Community 79 - "Test Session Fixtures"
Cohesion: 0.25
Nodes (3): _git_porcelain_set(), git_status_baseline(), pytest_sessionstart()

### Community 81 - "Regulatory Reference Registry"
Cohesion: 0.32
Nodes (3): get_regulation_text_for_sar(), get_regulatory_reference(), RegulationEntry

## Knowledge Gaps
- **56 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Instrument` connect `Watch Reports & Models` to `Circular Trading Detector`, `Live Detection API`, `Alert Lifecycle Manager`, `SEBI SAR Drafting`, `Alerts REST API`, `Threshold Registry & Worker`, `Data Retention Purge`, `Alert Model & DB Failure`, `Synthetic Orderflow Generator`, `Coordinated Pump Detector`, `Stage-2 Classifier`, `OHLCV Session Tests`, `Spoofing Detector`, `Detector Edge Cases`, `Watchlist Sample Data`, `Fyers Chain Parsing`, `Detector Sample Generator`, `Evidence Log Builder`, `Ingestion Volume Stress`, `Instruments API`, `Concurrent Alert Inserts`, `Per-Date Alert Rows`?**
  _High betweenness centrality (0.090) - this node is a cross-community bridge._
- **Are the 29 inferred relationships involving `Instrument` (e.g. with `create_or_update_alert()` and `generate_draft_sar()`) actually correct?**
  _`Instrument` has 29 INFERRED edges - model-reasoned connections that need verification._
- **Should `Ingest Error Types` be split into smaller, more focused modules?**
  _Cohesion score 0.0401863715783343 - nodes in this community are weakly interconnected._
- **Why does `Alert` connect `Alert Model & DB Failure` to `Concurrent Alert Inserts`, `Stage-2 Classifier`, `Live Detection API`, `Watch Reports & Models`, `Watchlist Sample Data`, `Alert Lifecycle Manager`, `Watch Report Builder`, `SEBI SAR Drafting`, `Evidence Access Audit API`, `Alerts REST API`, `Threshold Registry & Worker`, `Evidence Log Builder`, `Per-Date Alert Rows`, `Data Retention Purge`, `Synthetic Orderflow Generator`, `Instruments API`?**
  _High betweenness centrality (0.057) - this node is a cross-community bridge._
- **Are the 27 inferred relationships involving `Alert` (e.g. with `escalate_alert()` and `find_existing_open_alert()`) actually correct?**
  _`Alert` has 27 INFERRED edges - model-reasoned connections that need verification._
- **Should `Bhavcopy Ingest Tests` be split into smaller, more focused modules?**
  _Cohesion score 0.06626706626706627 - nodes in this community are weakly interconnected._
- **Why does `detect_basis_distortion()` connect `Basis Distortion Detector` to `Fyers Detector Adapters`, `Detector Edge Cases`, `Watchlist Sample Data`, `Fyers Chain Parsing`, `OI Manipulation Detector`, `Detector Sample Generator`, `Synthetic Orderflow Generator`, `Spoofing Detector`?**
  _High betweenness centrality (0.042) - this node is a cross-community bridge._