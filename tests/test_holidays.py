"""
NSE trading holidays: downloaded list (recorded real response, no network),
monthly refresh with merge, "possible holiday, unconfirmed" for weekdays
without a file in years without a list, and expiry moved off holidays.
"""
from datetime import date
from pathlib import Path

import pytest

from app.ingest import holidays as hol
from app.ingest.backfill import run_backfill
from app.ingest.fetch import DirectoryFetcher, SourceRefused
from app.ingest.quality import POSSIBLE_HOLIDAY, day_quality
from app.ingest.state import IngestState
from app.nirikshak_ai.normality.seasonality import Seasonality
from app.services.normality_service import calendar_config

REC = Path(__file__).resolve().parent / "fixtures" / "nse"
TODAY = date(2026, 11, 27)


class OneDay(DirectoryFetcher):
    """Serves the recorded holiday list whatever the day; other sources as recorded (none for 2025)."""
    def fetch(self, source, day):
        return super().fetch(source, TODAY if source.name == "holidays" else day)


def test_parse_recorded_list():
    days = hol.parse((REC / "20261127" / "holiday-master.json").read_bytes())
    assert len(days) == 20 and days["2026-01-26"] == "Republic Day" and days["2026-03-31"] == "Shri Mahavir Jayanti"


def test_refresh_monthly_merges_and_keeps_list_on_failure(tmp_path):
    st = IngestState(tmp_path)
    assert hol.refresh_holidays(tmp_path, OneDay(REC), TODAY, st) == "updated"
    assert hol.covered_years(tmp_path) == {2026} and date(2026, 12, 25) in hol.holidays(tmp_path)
    assert hol.refresh_holidays(tmp_path, OneDay(REC), date(2026, 12, 10), st) == "fresh"   # < 30 days old

    class Down:
        def fetch(self, source, day):
            raise SourceRefused("holidays: HTTP 403")

    assert hol.refresh_holidays(tmp_path, Down(), date(2027, 1, 5), st) == "failed"
    assert len(hol.holidays(tmp_path)) == 20                      # stored list kept
    assert st.status("holidays")["state"] == "unavailable"


def test_listed_holiday_not_requested_and_unlisted_year_flagged(tmp_path):
    from datetime import datetime

    from app.platform.clock import FixedClock
    from app.platform.profile import build_platform

    p = build_platform("laptop", data_dir=str(tmp_path / "d"))
    p.clock = FixedClock(datetime(2026, 11, 28, 6))
    f = OneDay(REC)
    # 2026-11-24 is a listed holiday; 2025-02-26 (Mahashivratri 2025) is in a year with no list.
    run_backfill(p, date(2026, 11, 24), date(2026, 11, 24), sources=["cm_bhavcopy"], fetcher=f)
    assert ("cm_bhavcopy", date(2026, 11, 24)) not in f.calls
    run_backfill(p, date(2025, 2, 26), date(2025, 2, 26), sources=["cm_bhavcopy"], fetcher=f)
    st = IngestState(p.data_dir)
    assert st.day_flag(date(2025, 2, 26)) == POSSIBLE_HOLIDAY
    assert day_quality(st, date(2025, 2, 26)) == "possible holiday, unconfirmed"
    assert day_quality(st, date(2026, 11, 23)) == "degraded"     # listed year, simply missing
    p.job_runner.shutdown()


@pytest.mark.parametrize("holiday,moved_to", [(date(2026, 3, 31), date(2026, 3, 30)),
                                              (date(2026, 11, 24), date(2026, 11, 23))])
def test_expiry_on_a_holiday_moves_to_previous_trading_day(tmp_path, holiday, moved_to):
    hol.refresh_holidays(tmp_path, OneDay(REC), TODAY)
    s = Seasonality(calendar_config(tmp_path))
    assert not s.is_expiry_day(holiday) and s.is_expiry_day(moved_to)
    assert s.key(moved_to) == "expiry_day"
    assert Seasonality(calendar_config()).is_expiry_day(holiday)   # without the list: unshifted
