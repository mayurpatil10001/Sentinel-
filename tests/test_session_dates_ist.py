"""Session dates from candle epochs are computed in Asia/Kolkata; the event-date migration is correct and idempotent."""
import json
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.db.models import (Alert, AlertFeatures, AlertStatusEvent, Base, DetectorCandidate, Instrument,
                           InstrumentType, Verdict)
from app.services import date_fix_service as dfs
from app.workers.detection_worker import _bar_date, ist_session_date, legacy_session_date

IST = ZoneInfo("Asia/Kolkata")
FIX = Path(__file__).parent / "fixtures" / "fyers"


def _epoch(y, m, d, hh=0, mm=0):
    return int(datetime(y, m, d, hh, mm, tzinfo=IST).timestamp())


@pytest.mark.parametrize("hh,mm", [(0, 0), (0, 1), (5, 29), (5, 30), (9, 15), (15, 30), (23, 59)])
def test_every_ist_time_of_day_maps_to_that_ist_date(hh, mm):
    ts = _epoch(2026, 11, 30, hh, mm)
    assert ist_session_date(ts) == date(2026, 11, 30) == _bar_date({"timestamp": ts})


def test_midnight_ist_candle_was_dated_a_day_early_by_the_old_conversion(monkeypatch):
    import time
    if time.timezone != -19800:          # the old bug depended on the machine time zone (here: IST)
        pytest.skip("old behaviour shown on an IST machine only")
    assert legacy_session_date(_epoch(2026, 11, 30)) == date(2026, 11, 29)


def test_recorded_fyers_candles_map_to_their_ist_dates():
    for f in ("history_D_RELIANCE_2026-11-17_30.json", "history_15_RELIANCE_2026-11-27_30.json"):
        for c in json.loads((FIX / f).read_text(encoding="utf-8"))["candles"]:
            assert ist_session_date(c[0]) == datetime.fromtimestamp(c[0], IST).date()
    import time
    if time.timezone == -19800:          # on an IST machine the old conversion agreed for Fyers' 00:00-UTC stamps
        daily = json.loads((FIX / "history_D_RELIANCE_2026-11-17_30.json").read_text(encoding="utf-8"))["candles"]
        assert dfs.date_map(daily) == {}


@pytest.fixture
def db():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(eng)
    s = sessionmaker(bind=eng)()
    yield s
    s.close()


def _alert(db, inst, pattern, day, score, occ=1, source="live_fyers"):
    st = datetime(day.year, day.month, day.day, 3, 45)
    a = Alert(instrument_id=inst.id, pattern_type=pattern, severity="high", score=score, accounts_involved=[],
              window_start=st, window_end=st + timedelta(hours=6, minutes=15), event_date=day, explanation="x",
              status="open", escalated_to_sebi=False, source=source, detected_at=st, occurrences=occ)
    db.add(a); db.commit()
    return a


def test_migration_shifts_merges_rekeys_and_is_idempotent(db, monkeypatch, tmp_path):
    monkeypatch.setattr("app.db.session._MIGRATION_AUDIT_LOG", tmp_path / "audit.log")
    inst = Instrument(id=str(uuid.uuid4()), symbol="RELIANCE", exchange="NSE", instrument_type=InstrumentType.EQUITY)
    db.add(inst); db.commit()
    wrong, right = date(2026, 11, 29), date(2026, 11, 30)
    moved = _alert(db, inst, "volume_spike", wrong, 0.9, occ=2)          # dated a day early, higher score
    keeper_target = _alert(db, inst, "volume_spike", right, 0.6, occ=3)  # already at the right date
    alone = _alert(db, inst, "price_anomaly", wrong, 0.7)                 # no collision: just moves
    untouched = _alert(db, inst, "volume_spike", date(2026, 11, 27), 0.5)
    db.add_all([AlertStatusEvent(alert_id=keeper_target.id, kind="transition", from_status="open",
                                 to_status="investigating", reason="looking into this volume", actor="asha"),
                Verdict(alert_id=keeper_target.id, label="false_positive", source="analyst", reviewer="asha",
                        weight=1.0, notes=""),
                AlertFeatures(alert_id=keeper_target.id, schema_version=2, features=[1.0], feature_names=["x"],
                              context={}, history=[]),
                DetectorCandidate(symbol="RELIANCE", pattern_type="volume_spike", threshold_name="volume_spike_medium_x",
                                  segment="liquid|equity", value=2.5, threshold_value=3.0, event_date=wrong,
                                  evidence={}, source="live_fyers")])
    db.commit()
    moved_id, target_id, alone_id, untouched_id = moved.id, keeper_target.id, alone.id, untouched.id
    candles = [[_epoch(2026, 11, 30)], [_epoch(2026, 11, 27, 5, 30)]]          # midnight IST, and a normal stamp
    found = dfs.find_affected(db, lambda s, a, b: candles)
    assert sorted(x["id"] for x in found["alerts"]) == sorted([moved_id, alone_id])
    assert [x["new_date"] for x in found["near_misses"]] == ["2026-11-30"]
    out = dfs.apply(db, found)
    assert out == {"alerts_moved": 1, "alerts_merged": 1, "near_misses_moved": 1, "near_misses_dropped": 0}
    rows = {(a.pattern_type, a.event_date): a for a in db.query(Alert).all()}
    vs = rows[("volume_spike", right)]
    assert vs.id == moved_id and vs.score == 0.9 and vs.occurrences == 5                 # highest score kept, summed
    assert db.get(Alert, target_id) is None
    assert db.query(Verdict).one().alert_id == moved_id                                   # re-keyed, content same
    assert db.query(AlertStatusEvent).one().alert_id == moved_id
    assert db.query(AlertFeatures).one().alert_id == moved_id
    assert rows[("price_anomaly", right)].id == alone_id and rows[("volume_spike", date(2026, 11, 27))].id == untouched_id
    assert rows[("price_anomaly", right)].window_start == datetime(2026, 11, 30, 3, 45)
    assert db.query(DetectorCandidate).one().event_date == right
    log = (tmp_path / "audit.log").read_text(encoding="utf-8")
    assert f"keeper_id={moved_id}" in log and f"id={target_id}" in log           # merged ID in the audit log
    again = dfs.find_affected(db, lambda s, a, b: candles)
    assert again["alerts"] == [] and again["near_misses"] == []                            # idempotent
    assert dfs.apply(db, again) == {"alerts_moved": 0, "alerts_merged": 0, "near_misses_moved": 0,
                                    "near_misses_dropped": 0}
    assert db.execute(text("SELECT COUNT(*) FROM alert_date_fixes")).scalar() == 2


def test_backup_is_written_before_changes(tmp_path):
    p = tmp_path / "live.db"
    eng = create_engine(f"sqlite:///{p}")
    Base.metadata.create_all(eng)
    eng.dispose()
    out = dfs.backup(str(p), str(tmp_path / "backups"))
    assert out.exists() and out.stat().st_size > 0
