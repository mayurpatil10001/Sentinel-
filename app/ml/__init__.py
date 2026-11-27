# app/ml/__init__.py
"""
Rule-only scoring components (no ML model).

Modules:
  features.py      — Signal → feature vector extraction
  scorer.py        — rule-only weighted scorer (ml_anomaly_score is always None)
  ohlcv_scorer.py  — OHLCV detector grouping; returns (None, "rule_only")

The serialized Isolation Forest / classifier were removed (audit E10/E11);
they are replaced by Nirikshak AI (build prompt Phases 3–7).
"""
