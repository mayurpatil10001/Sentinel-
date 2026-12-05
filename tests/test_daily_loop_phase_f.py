"""
tests/test_daily_loop_phase_f.py
================================
Architecture Phase F: the daily loop with champion/challenger, the synthetic
injection benchmark, KB events, shadow learned baselines, scheduler entry,
and the Daily Briefing / Model Lab views. Market data is SYNTHETIC
(tests/test_normality_phase_c.Market) written into the MarketStore by a
fixture "ingest"; the clock is injected.
"""
import importlib.util
import json
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from app.ingest.state import IngestState
from app.nirikshak_ai.daily_loop import BRIEFING, EVENTS, KB, LAB
from app.platform.clock import FixedClock
from app.platform.profile import build_platform
from app.services import daily_service
from tests.test_normality_phase_c import Market, trading_days

pytestmark = pytest.mark.timeout(400)       # the shared fixture runs 35 full daily cycles (about 105 s)

DAYS = trading_days(date(2025, 3, 3), 60)


def file_db(path):
    """A throw-away alerts DB (holds daily_cycle_runs + scheduler_lock), patched in like conftest.memory_db."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.db.session as session_mod
    from app.db.models import Base
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    session_mod.enable_sqlite_pragmas(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


@pytest.fixture(autouse=True)
def _own_db(memory_db):
    return memory_db


def clear_claims():
    import app.db.session as session_mod
    from app.db.models import DailyCycleRun
    db = session_mod.SessionLocal()
    db.query(DailyCycleRun).delete()
    db.commit()
    db.close()
STEPS = {"ingest", "score", "detect", "intelligence", "adapt", "evaluate", "promote", "report",
         *(k + s for k in ("network", "fingerprints", "forecast") for s in ("", "_peak_mb"))}


def make(tmp_path, name="d", seed=4, data_dir=None):
    p = build_platform("laptop", data_dir=str(data_dir or tmp_path / name))
    p.clock = FixedClock(datetime(2025, 3, 3, 14, 0))
    mkt, state = Market(seed=seed), IngestState(p.data_dir)
    fo_syms = mkt.symbols[:20]
    cache = {d: mkt.day(d) for d in DAYS}           # precomputed: ingest order can't change the data

    def ingest(day, broken=False):
        if broken:                                     # nothing published / gate failure
            state.record_gate(day, "cm_bhavcopy", False, 0, [{"check": "schema", "passed": False, "detail": "x"}])
            return
        dd = cache[day]
        p.market_store.write("cm_bhavcopy", day, pd.DataFrame({
            "symbol": dd.symbols, "series": "EQ", "isin": "X", "open": dd.close, "high": dd.high, "low": dd.low,
            "close": dd.close, "volume": dd.volume.astype("int64"), "turnover": dd.turnover}))
        p.market_store.write("delivery", day, pd.DataFrame({"symbol": dd.symbols, "series": "EQ",
                                                            "delivery_pct": dd.delivery_pct}))
        rng = np.random.default_rng(day.toordinal())
        i = [dd.symbols.index(s) for s in fo_syms]
        p.market_store.write("fo_bhavcopy", day, pd.DataFrame({
            "instrument": "STF", "symbol": fo_syms, "expiry": "2025-12-30", "strike": np.nan, "option_type": "",
            "close": dd.close[i] * (1.004 + rng.normal(0, 0.0005, 20)), "underlying": dd.close[i],
            "oi": 1e6, "oi_change": rng.normal(0, 2e4, 20)}))
        for src in ("cm_bhavcopy", "delivery"):
            state.record_gate(day, src, True, 60, [])

    return p, ingest


def cycle(p, ingest, day, **kw):
    p.clock.set(datetime.combine(day, datetime.min.time()) + timedelta(hours=14))   # 19:30 IST
    return daily_service.run_daily_cycle(p, day, ingest=ingest, verdicts=lambda: 0, **kw)


def kb_dump(p) -> list:
    return [json.dumps(p.model_store.load(KB, v), sort_keys=True) for v in p.model_store.versions(KB)]


# ── acceptance: 60-day replay ─────────────────────────────────────────────────

@pytest.mark.nightly
@pytest.mark.timeout(1200)  # 60 (or 2×60) full daily cycles with the large benchmark
def test_60_day_replay_completes_and_logs_each_step(tmp_path):
    p, ingest = make(tmp_path)
    briefs = [cycle(p, ingest, d) for d in DAYS]
    kb = p.model_store.versions(KB)                          # retention keeps the last 20 + every 20th + the lineage
    assert kb[-1] == 60 and len(kb) < 60 and len(p.model_store.versions(BRIEFING)) == 60
    assert all(set(b["timing_s"]) == STEPS for b in briefs)
    assert {b["decision"] for b in briefs} <= {"promoted", "rejected", "not_evaluable"}
    promoted = sum(b["decision"] == "promoted" for b in briefs)        # includes "promoted (cold start)"
    # Regression: warm-up days (no L3 scores) must not count as case history and freeze the champion.
    assert not any("case count" in r for b in briefs for r in b["reasons"])
    # warm-up days are "not_evaluable"; once the anomaly models score, the champion must not freeze. Since 2026-12-05 a
    # warm champion with equal metrics is kept (not_evaluable), so the count of promotions is no longer ≥ 30 (9 of 60
    # here: 21 warm-up, 30 equal): every scoring day is decided by the rule instead.
    from app.nirikshak_ai.daily_loop import _same
    scoring = [b for b in briefs if "still warming up" not in "".join(b["reasons"])]
    cold = [b for b in scoring if b["decision"] == "promoted" and b["metrics"].get("cold_start")]
    assert promoted >= 1 and len(cold) <= 1 and all(c is scoring[0] for c in cold)   # cold start: first scoring day only
    for b in scoring[1:]:                                    # warm champion: equal → kept, never promoted
        assert (b["decision"] == "not_evaluable") == _same(b["metrics"]) or b["decision"] == "rejected", b["reasons"]
        assert not (b["decision"] == "promoted" and _same(b["metrics"]))
    assert sum(b["decision"] == "rejected" for b in briefs) <= 10
    events = [p.model_store.load(EVENTS, v)["type"] for v in p.model_store.versions(EVENTS)]
    assert events.count("daily_cycle_started") == 60
    assert sum(e.startswith("challenger_") for e in events) == 60
    last = briefs[-1]
    assert last["metrics"]["recall_challenger"] is not None and "quiet_days_used" in last["metrics"]
    assert last["benchmark_note"].startswith("Synthetic") and len(last["cases"]) <= 20
    p.job_runner.shutdown()


@pytest.mark.nightly
@pytest.mark.timeout(1200)  # 60 (or 2×60) full daily cycles with the large benchmark
def test_replaying_the_same_60_days_twice_gives_identical_kb_versions(tmp_path):
    a, ia = make(tmp_path, "a")
    b, ib = make(tmp_path, "b")
    for d in DAYS:
        cycle(a, ia, d)
    clear_claims()                       # b replays the same dates: a fresh "process history"
    for d in DAYS:
        cycle(b, ib, d)
    assert kb_dump(a) == kb_dump(b)
    lab = lambda p: [json.dumps(p.model_store.load(LAB, v), sort_keys=True) for v in p.model_store.versions(LAB)]
    assert lab(a) == lab(b)
    a.job_runner.shutdown()
    b.job_runner.shutdown()


# ── champion / challenger ─────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def _warm_dir(tmp_path_factory):
    """35 daily cycles, run once per module; each test gets a copy of the data directory."""
    import app.db.session as session_mod
    import app.scheduler as sched

    root = tmp_path_factory.mktemp("warm")
    p, ingest = make(root)
    factory = file_db(root / "alerts.db")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(session_mod, "SessionLocal", factory)
        mp.setattr(sched, "SessionLocal", factory)
        for d in DAYS[:35]:
            cycle(p, ingest, d)
    p.job_runner.shutdown()
    return p.data_dir


@pytest.fixture
def warmed(tmp_path, _warm_dir):
    import shutil

    shutil.copytree(_warm_dir, tmp_path / "w")
    p, ingest = make(tmp_path, data_dir=tmp_path / "w")
    yield p, ingest
    p.job_runner.shutdown()


def test_good_challenger_is_promoted(warmed):
    p, ingest = warmed
    b = cycle(p, ingest, DAYS[35])
    from app.nirikshak_ai.daily_loop import _same
    assert not (b["decision"] == "promoted" and _same(b["metrics"]))      # the champion here is warm: equal never promotes
    # equal on every shown measure → not_evaluable (2026-12-05): the champion stays, the challenger keeps learning
    if b["decision"] == "not_evaluable":
        assert "measured exactly the same" in b["reasons"][0] and p.model_store.load(KB).get("candidate")
    else:
        assert b["decision"] == "promoted" and b["reasons"] == []
        assert p.model_store.load(KB)["day"] == DAYS[35].isoformat()


def test_corrupted_challenger_is_rejected_and_champion_kept(warmed):
    p, ingest = warmed
    before = p.model_store.load(KB)["brain"]

    def corrupt(ch):
        ch.l1.baselines.mad[:] = np.inf

    b = cycle(p, ingest, DAYS[35], challenger_hook=corrupt)
    assert b["decision"] == "rejected" and "corrupted" in b["reasons"][0]
    assert p.model_store.load(KB)["brain"] == before
    ev = p.model_store.load(EVENTS)
    assert ev["type"] == "challenger_rejected" and ev["reasons"]


def test_scrambled_but_finite_weights_are_caught_by_the_checks(warmed):
    p, ingest = warmed
    before = p.model_store.load(KB)["brain"]

    def scramble(ch):
        rng = np.random.default_rng(0)
        ch.l3.maha.groups = {k: {**g, "mu": g["mu"] + rng.normal(0, 3, g["mu"].shape)}
                             for k, g in ch.l3.maha.groups.items()}
        ch.l3.hst.r = rng.permutation(ch.l3.hst.r.ravel()).reshape(ch.l3.hst.r.shape)

    b = cycle(p, ingest, DAYS[35], challenger_hook=scramble)
    assert b["decision"] == "rejected", b["metrics"]
    assert any("false-alert" in r or "recall" in r or "case count" in r for r in b["reasons"])
    assert p.model_store.load(KB)["brain"] == before


def test_gate_failure_learns_nothing(warmed):
    p, ingest = warmed
    before = kb_dump(p)
    b = cycle(p, lambda d: ingest(d, broken=True), DAYS[35])
    assert b["decision"] == "no_learning" and b["data_quality"] == "degraded"
    assert kb_dump(p) == before
    assert p.model_store.load(EVENTS)["type"] == "data_gate_failed"
    assert cycle(p, ingest, DAYS[36])["decision"] in ("promoted", "rejected", "not_evaluable")   # next day carries on


def test_same_day_twice_is_skipped(warmed):
    p, ingest = warmed
    cycle(p, ingest, DAYS[35])
    n = len(p.model_store.versions(KB))
    assert cycle(p, ingest, DAYS[35])["decision"] == "skipped" and len(p.model_store.versions(KB)) == n


def test_benchmark_is_seeded_and_finds_injections(warmed):
    from app.nirikshak_ai.benchmark import SINGLE, medium_recall, run_benchmark
    from app.nirikshak_ai.daily_loop import Brain
    from app.services import normality_service

    p, ingest = warmed
    ingest(DAYS[35])
    brain = Brain()
    brain.load_state_dict(p.model_store.load(KB)["brain"])
    dd = normality_service.build_day_data(p.market_store, DAYS[35])
    quiet = np.arange(20, 60)
    r1 = run_benchmark(brain, dd, np.arange(60), 123)
    r2 = run_benchmark(brain, dd, np.arange(60), 123)
    assert r1 == r2 and set(r1["templates"]) == set(SINGLE) and r1["synthetic"]
    pump = r1["templates"]["pump"]
    assert set(pump) == {"weak", "medium", "strong"}
    assert pump["strong"]["recall@100"] >= pump["weak"]["recall@100"]
    assert pump["strong"]["recall@20"] >= 0.8                       # 8σ of the real spread stands out
    assert r1["templates"]["pinning"]["note"] == "EOD approximation, not used for promotion"
    assert medium_recall(r1) is not None
    r3 = run_benchmark(brain, dd, quiet, 123)          # no F&O instruments in the pool
    assert "not enough eligible" in r3["templates"]["basis_distortion"]["note"]


# ── scheduler entry ───────────────────────────────────────────────────────────

def test_scheduled_cycle_waits_for_evening_and_runs_once(tmp_path, monkeypatch):
    import app.ingest.backfill as bf

    p, ingest = make(tmp_path)
    monkeypatch.setattr(bf, "run_backfill", lambda platform, s, e, sources=None, **k: ingest(s))
    monkeypatch.setattr(daily_service, "_verdict_count", lambda: 0)
    monkeypatch.setattr(daily_service, "_sebi_orders", lambda: None)
    d = DAYS[0]
    assert daily_service.scheduled_daily_cycle(p, datetime.combine(d, datetime.min.time()).replace(hour=17)) is None
    sat = d + timedelta(days=(5 - d.weekday()) % 7)
    assert daily_service.scheduled_daily_cycle(p, datetime.combine(sat, datetime.min.time()).replace(hour=19)) is None
    out = daily_service.scheduled_daily_cycle(p, datetime.combine(d, datetime.min.time()).replace(hour=19))
    assert out and out["day"] == d.isoformat()
    assert daily_service.scheduled_daily_cycle(p, datetime.combine(d, datetime.min.time()).replace(hour=20)) is None
    p.job_runner.shutdown()


def test_scheduler_registers_the_daily_job(monkeypatch):
    import app.scheduler as sched

    class Fake:
        def __init__(self, **kw):
            self.jobs, self.running = [], False

        def add_job(self, fn, trigger, id, **kw):
            self.jobs.append(id)

        def start(self):
            self.running = True

    monkeypatch.setattr(sched, "BackgroundScheduler", Fake)
    monkeypatch.setattr(sched, "_scheduler", None)
    monkeypatch.setattr(sched, "acquire_lease", lambda db, **k: True)
    s = sched.start_scheduler(5)
    assert s.jobs == ["sentinel_scan", "nirikshak_daily_cycle"]
    monkeypatch.setattr(sched, "_scheduler", None)


# ── desktop ───────────────────────────────────────────────────────────────────

qt = pytest.mark.skipif(importlib.util.find_spec("PySide6") is None or importlib.util.find_spec("pytestqt") is None,
                        reason="PySide6 / pytest-qt not installed (requirements-desktop.txt)")


@qt
def test_briefing_and_model_lab_views(qtbot, warmed, monkeypatch):
    import app.platform.profile as prof
    from desktop.views.briefing import BriefingView, ModelLabView

    p, ingest = warmed
    monkeypatch.setattr(prof, "_shared", p)

    class Ctx:
        def run_task(self, fn, on_result):
            on_result(fn())

    v = BriefingView(Ctx())
    qtbot.addWidget(v)
    v.refresh()
    assert v.t_day.value.text() == DAYS[34].isoformat() and "SYNTHETIC" in v.note.text()
    lab = ModelLabView(Ctx())
    qtbot.addWidget(lab)
    lab.refresh()
    assert lab.model.rowCount() == 35 and "35 daily cycle(s)" in lab.summary.text()
