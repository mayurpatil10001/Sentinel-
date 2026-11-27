"""
tests/test_no_pickle_models.py
==============================
The serialized pseudo-ML models (Isolation Forest / stage-2 classifier) are
gone (audit E10/E11). Scoring is rule-only:

  - a live scan writes alerts with ml_anomaly_score=None, score_method="rule_only"
  - nothing under app/ uses pickle
"""
import shutil
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Alert, Base, Instrument, InstrumentType

REPO = Path(__file__).resolve().parent.parent


def _bar(close, volume, day_offset):
    d = date(2026, 10, 1) + timedelta(days=day_offset)
    return {
        "date": d.isoformat(), "open": close * 0.99, "high": close * 1.01,
        "low": close * 0.98, "close": close, "volume": volume,
        "timestamp": int(datetime(d.year, d.month, d.day, 10, 0).timestamp()),
    }


def test_live_scan_alerts_have_no_ml_score():
    from app.services.scan_service import _run_scan

    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Instrument(id="rel-01", symbol="RELIANCE", exchange="NSE",
                      instrument_type=InstrumentType.EQUITY, source="live_fyers"))
    db.commit()

    avg_vol = 100_000
    bars = [_bar(1000 * (1 + 0.003 * ((i % 3) - 1)), avg_vol, i) for i in range(20)]
    bars.append(_bar(1090.0, avg_vol * 12, 20))  # +9% on 12x volume: fires detectors

    adapter = MagicMock()
    adapter.get_quotes_normalized.return_value = [
        {"symbol": "NSE:RELIANCE-EQ", "ltp": 1090.0, "volume": avg_vol * 12}
    ]
    adapter.get_history.return_value = bars
    adapter.get_connection_status.return_value = {"token_valid": True, "app_id_prefix": "TEST"}

    with patch("app.services.scan_service._get_adapter", return_value=adapter):
        _run_scan(db, [("RELIANCE", "EQUITY")], mode="manual")

    alerts = db.query(Alert).all()
    assert alerts, "the pump bar should produce at least one alert"
    for a in alerts:
        assert a.ml_anomaly_score is None
        assert a.score_method == "rule_only"
    db.close()


def test_ohlcv_scorer_returns_no_ml_score():
    from app.ml.ohlcv_scorer import build_feature_vector, get_scorer

    fv = build_feature_vector("X", date(2026, 10, 1), [{"pattern_type": "volume_spike", "score": 0.9}])
    assert get_scorer().score(fv) == (None, "rule_only")


@pytest.mark.skipif(shutil.which("git") is None, reason="git not available")
def test_no_pickle_under_app():
    result = subprocess.run(
        ["git", "grep", "-n", "pickle", "--", "app"],
        cwd=REPO, capture_output=True, text=True,
    )
    # git grep exits 1 when nothing matches.
    assert result.returncode == 1, f"pickle still referenced under app/:\n{result.stdout}"
    assert result.stdout == ""
