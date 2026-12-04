"""Risk forecast (NIRIKSHAK_JKL_SPEC Phase L)."""
import uuid
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Alert, Base, Case, Instrument, InstrumentType, SebiOrder, SebiOrderReview, Verdict
from app.nirikshak_ai import forecast as fc, fusion as fu
from app.platform.profile import build_platform
from app.services import forecast_service as fs

DAYS = [d.date() for d in pd.bdate_range("2025-01-01", periods=160)]
STOCKS = [f"S{i:03d}" for i in range(60)]


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/t.db")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()
    engine.dispose()


@pytest.fixture
def platform(tmp_path):
    p = build_platform("laptop", data_dir=str(tmp_path / "data"))
    yield p
    p.market_store.close()


def market(ms, days, seed=1):
    for d in days:
        rng = np.random.default_rng([seed, d.toordinal()])
        n = len(STOCKS)
        cm = pd.DataFrame({"symbol": STOCKS, "isin": ["INF0", *["INE0"] * (n - 1)], "close": 100.0, "volume": 1000.0, "turnover": np.arange(1, n + 1) * 1e6 * rng.uniform(0.9, 1.1, n)})
        ms.write("cm_bhavcopy", d, cm)
        ms.write("delivery", d, pd.DataFrame({"symbol": STOCKS, "delivery_pct": rng.uniform(10, 90, n)}))
        ms.write("residuals", d, pd.DataFrame({"symbol": STOCKS, "log_return_pz": rng.normal(size=n), "regime": "calm"}))
        listed = [s for s in STOCKS if rng.uniform() < 0.1]
        ms.write("asm", d, pd.DataFrame({"symbol": listed}, dtype=object))
        ms.write("price_bands", d, pd.DataFrame({"symbol": STOCKS[:3], "band_from_pct": 10.0, "band_to_pct": [5.0, 10.0, 20.0]}))


def confirm(db, symbol, day, given=None, source="eod_daily"):
    inst = db.query(Instrument).filter_by(symbol=symbol).first()
    if inst is None:
        inst = Instrument(id=str(uuid.uuid4()), symbol=symbol, exchange="NSE", instrument_type=InstrumentType.EQUITY)
        db.add(inst)
    at = datetime.combine(given or day, datetime.min.time())
    a = Alert(id=str(uuid.uuid4()), instrument_id=inst.id, pattern_type="pump_and_dump", severity="high", score=0.8, explanation="x", event_date=day, detected_at=at, source=source, accounts_involved=[], window_start=at, window_end=at)
    v = Verdict(id=str(uuid.uuid4()), alert_id=a.id, label="confirmed_manipulation", source="analyst", reviewer="r", weight=1.0, created_at=at)
    db.add_all([a, v])
    db.flush()
    db.add(Case(alert_id=a.id, instrument_id=inst.id, verdict_id=v.id, label=v.label, event_date=day, pattern_type=a.pattern_type, features=[], feature_names=[], context={}, weight=1.0))
    db.commit()


def test_later_data_never_changes_an_earlier_forecast(tmp_path, db, platform):
    market(platform.market_store, DAYS[:60])
    confirm(db, "S005", DAYS[20])
    fs.run_day(platform, db, DAYS[40])
    before = platform.market_store.read("forecast", DAYS[40], DAYS[40])
    market(platform.market_store, DAYS[41:60], seed=99)                      # a different future
    confirm(db, "S007", DAYS[45])
    confirm(db, "S009", DAYS[30], given=DAYS[50])                            # an old event that was only confirmed later
    fs.run_day(platform, db, DAYS[40])
    pd.testing.assert_frame_equal(platform.market_store.read("forecast", DAYS[40], DAYS[40]), before)


def test_the_ledger_is_scored_only_when_each_horizon_has_passed(db, platform):
    ms, made = platform.market_store, DAYS[0]
    ms.write("forecast", made, pd.DataFrame({"symbol": STOCKS}))
    for h in fc.HORIZONS:
        assert fs.resolved_days(ms, made + timedelta(days=h - 1), h) == [] and fs.resolved_days(ms, made + timedelta(days=h), h) == [made]
    for symbol, after in (("S001", 0), ("S002", 1), ("S003", 30), ("S004", 31), ("S005", 90), ("S006", 91)):
        confirm(db, symbol, made + timedelta(days=after))
    found = fs.events(db, made + timedelta(days=200))
    assert set(fs.outcomes(found, made, 30)) == {"S002", "S003"} and set(fs.outcomes(found, made, 90)) == {"S002", "S003", "S004", "S005"}


def test_labels_come_from_people_and_orders_and_never_from_demo_alerts(db):
    confirm(db, "S001", DAYS[5])
    confirm(db, "S002", DAYS[5], source="synthetic_demo")
    o = SebiOrder(url="https://www.sebi.gov.in/a.html", order_date=DAYS[90], title="t", status="confirmed", fields={})
    db.add(o)
    db.flush()
    db.add(SebiOrderReview(order_id=o.id, decision="confirmed", reviewer="r", created_at=datetime.combine(DAYS[95], datetime.min.time()),
                           fields={"outcome": "confirmed", "symbol": "S003", "period_start": DAYS[10].isoformat()}))
    db.commit()
    assert [(e["symbol"], e["weight"]) for e in fs.events(db, DAYS[100])] == [("S001", 1.0), ("S003", 3.0)]
    assert [e["symbol"] for e in fs.events(db, DAYS[94])] == ["S001"]


def test_until_30_confirmed_cases_there_is_only_the_labelled_rule_index(db, platform):
    market(platform.market_store, DAYS[:25])
    for d in DAYS[20:25]:
        prior, summary = fs.run_day(platform, db, d)
    assert summary["label"] == "Rule-based risk index — model not yet trained (0/30 resolved)" and len(summary["top"]) == 25
    df = platform.market_store.read("forecast", DAYS[24], DAYS[24])
    assert (df["risk_30d"] == df["risk_index"]).all() and not df["trained_30d"].any() and df["weak_30d"].isna().all()
    assert "S000" not in set(df["symbol"]) and len(df) == len(STOCKS) - 1         # a fund
    assert df["risk_index"].between(0, 1).all() and max(prior.values()) == 1.0
    assert platform.model_store.load("forecast_30d") is None                  # weak labels alone train nothing


def test_the_model_takes_over_after_30_confirmed_cases(db, platform):
    ms = platform.market_store
    market(ms, DAYS[:100])
    for d in DAYS[20:60:2]:
        fs.run_day(platform, db, d)
    for i in range(30):
        assert fs.positives(fs.events(db, DAYS[99]), fs.resolved_days(ms, DAYS[99], 30), 30) == i
        confirm(db, STOCKS[i % 10], DAYS[30 + i])
    _, summary = fs.run_day(platform, db, DAYS[99])
    df = ms.read("forecast", DAYS[99], DAYS[99])
    assert summary["label"] == "Model trained on 30 confirmed cases" and df["trained_30d"].all() and df["weak_30d"].notna().all() and df["trained_90d"].all()
    small = df.set_index("symbol")["risk_30d"]
    assert small[STOCKS[1:10]].mean() > 2 * small[STOCKS[10:]].mean()
    for key in ("strong", "weak"):
        assert platform.model_store.load("forecast_30d")[key]["kept"] <= 1


def test_the_model_beats_the_rule_index_when_structure_drives_targeting():
    rng = np.random.default_rng(4)
    weights, names = fs.config()["weights"], list(fc.FEATURES)

    def day(seed):
        x = rng.uniform(size=(400, len(names)))
        z = 9 * x[:, names.index("promoter_holding")] + 6 * x[:, names.index("low_delivery")] - 15
        y = (rng.uniform(size=400) < 1 / (1 + np.exp(-z))).astype(int)
        return seed, x, y, np.ones(400)
    state = fc.train([day(i) for i in range(60)])
    _, x, y, _ = [np.concatenate(v) if i else v for i, v in enumerate(zip(*[day(100 + i) for i in range(10)]))]
    index = fc.rule_index(x, weights)[0]
    p = fc.predict(state, x)[0]
    base = np.full(len(y), y.mean())
    assert fc.scores(p, y)["brier"] < min(fc.scores(index, y)["brier"], fc.scores(base, y)["brier"])
    assert abs(p.mean() - y.mean()) < 0.03                                     # the sample's share of cases isn't mistaken for the real one


def test_a_forecast_alone_never_makes_a_case():
    quiet = fu.components(detector=0.0, anomaly=0.0, forecast_prior=1.0)
    assert fu.priority(quiet, fu.FIXED)[0] == 0.0
    busy = fu.components(detector=0.8, anomaly=0.5)
    with_prior, breakdown = fu.priority({**busy, fu.FORECAST: 1.0}, fu.FIXED)
    assert fu.priority(busy, fu.FIXED)[0] < with_prior and breakdown[fu.FORECAST] <= 0.1 * with_prior + 1e-3


def test_a_stock_is_listed_only_by_a_signal_or_an_anomaly(monkeypatch):
    from types import SimpleNamespace
    from app.nirikshak_ai.daily_loop import DailyLoop
    loop = object.__new__(DailyLoop)
    loop.cfg = {"case_threshold": 3.0, "analyst_budget": 20, "max_pattern_share": 1.0}
    loop._fusion_weights = lambda: fu.FIXED
    loop._intel = {"components": {"forecast_prior": {"S001": 1.0}}}
    res = SimpleNamespace(l1=SimpleNamespace(symbols=["S001"], cusum=None, regime="calm"),
                          l3=SimpleNamespace(anomaly_score=[0.9], anomaly_z=[2.9], attribution=np.zeros((1, 50)), winner=[], driver=[]))
    assert loop._cases(res, []) == []
