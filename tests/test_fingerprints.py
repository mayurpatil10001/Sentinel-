"""SEBI order reader, case library and matching (NIRIKSHAK_JKL_SPEC Phase K)."""
import io
import json
import uuid
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import (
    Alert, Base, Case, Fingerprint, Instrument, InstrumentType, KbVersion, SebiOrder, SebiOrderReview, Verdict, VerdictImmutable,
)
from app.ingest.disclosures import PAN, without_pan
from app.ingest.sebi_extract import extract
from app.nirikshak_ai.fingerprints import match
from app.nirikshak_ai.normality import NormalityEngine
from app.platform.profile import build_platform
from app.services import fingerprint_service as fp, network_service, normality_service, sebi_order_service as so

FIX = Path(__file__).parent / "fixtures" / "sebi"
ORDERS = json.loads((FIX / "orders.json").read_text(encoding="utf-8"))
NOTHING = {"profile": {}, "rotation": [], "entities": set()}


# ── matching ─────────────────────────────────────────────────────────────────
def slow_dtw(a, b):
    """Textbook DTW with the same band, in plain Python."""
    t, used = len(a), max(1, sum(1 for c in range(a.shape[1]) if np.any(a[:, c]) or np.any(b[:, c])))
    d = {(0, 0): 0.0}
    for i in range(1, t + 1):
        for j in range(1, t + 1):
            if abs(i - j) <= match.BAND:
                cost = sum((float(x) - float(y)) ** 2 for x, y in zip(a[i - 1], b[j - 1]))
                d[i, j] = cost + min(d.get(k, np.inf) for k in ((i - 1, j), (i, j - 1), (i - 1, j - 1)))
    return d[t, t] / (t * used)


def test_dtw_matches_the_reference_and_the_bound_never_exceeds_it():
    rng = np.random.default_rng(3)
    q = match.resample(rng.normal(size=(25, 4)))
    refs = np.array([match.resample(np.hstack([rng.normal(size=(int(n), 3)), np.zeros((int(n), 1))])) for n in rng.integers(10, 90, 12)])
    d = match.dtw(q, refs)
    assert d == pytest.approx([slow_dtw(q, r) for r in refs])
    assert np.all(match.lb_keogh(q, refs) <= d + 1e-12)


def pump(days, rng):
    """Volume first, then price, then a volume peak with falling delivery."""
    t = np.linspace(0, 1, days)[:, None]
    base = np.hstack([np.clip(5 * (t - 0.3), 0, None), 4 * np.exp(-((t - 0.6) / 0.25) ** 2), 1 - 3 * t, 9 * t, 6 * t * (1 - t), np.clip(7 * (t - 0.3), 0, None),
                      (t > 0.6) * 1.0, np.floor(4 * t)])
    return base + rng.normal(size=base.shape) * 0.2


def test_a_planted_case_is_found_whole_stretched_and_half_way():
    rng = np.random.default_rng(5)
    cases = [{**NOTHING, "seq": rng.normal(size=(int(n), 8))} for n in rng.integers(30, 90, 80)] + [{**NOTHING, "seq": pump(60, rng)}]
    best = lambda seq: match.top_matches({**NOTHING, "seq": seq}, cases, set(), match.WEIGHTS)[0]
    same = best(cases[-1]["seq"])
    assert same["case"] == 80 and same["similarity"] == pytest.approx(1.0)
    stretched, half = best(pump(85, rng)), best(pump(60, rng)[:30])
    assert stretched["case"] == 80 and stretched["similarity"] > 0.6
    assert half["case"] == 80 and half["similarity"] > 0.5 and half["days"] < 60


def test_pruning_gives_the_same_answer_as_comparing_everything(monkeypatch):
    rng = np.random.default_rng(8)
    cases = [{**NOTHING, "seq": pump(int(n), rng) + rng.normal(size=(int(n), 8)) * k} for k, n in zip(np.linspace(0, 4, 150), rng.integers(25, 80, 150))]
    stock = {**NOTHING, "seq": pump(40, rng)}
    fast = match.top_matches(stock, cases, set(), match.WEIGHTS)
    monkeypatch.setattr(match, "lb_keogh", lambda q, refs: np.zeros(len(refs)))
    assert match.top_matches(stock, cases, set(), match.WEIGHTS) == fast


def test_parts_and_missing_data():
    assert match.rotation(list("aab"), list("ab")) == pytest.approx(2 / 3) and match.rotation([], ["a"]) is None
    assert match.entities({1, 2}, {2, 3}, set()) == pytest.approx(1 / 3)
    assert match.entities({1, 2}, {2, 3}, {2}) == pytest.approx(0.1 / 2.1)               # a shared everyday trader says little
    assert match.profile({"a": 1.0, "b": -1.0}, {"a": 0.5, "b": -0.5}) == pytest.approx(1.0) and match.profile({"a": 1.0}, {"a": 1.0}) is None
    assert match.combine({"shape": 0.8, "profile": None, "rotation": None, "entities": None}, match.WEIGHTS) == pytest.approx(0.8)


# ── reading orders ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("order", ORDERS, ids=[o["title"][:60] for o in ORDERS])
def test_extraction_on_recorded_orders(order):
    assert extract(order["text"], order["title"]) == order["expected"]


def test_recorded_orders_cover_the_cases_and_have_no_tax_ids():
    seen = [o["expected"] for o in ORDERS]
    assert len(seen) == 10 and {"interim", "final"} == {e["order_type"] for e in seen} and {"confirmed", "dismissed", ""} == {e["outcome"] for e in seen}
    assert not PAN.search("".join(o["text"] for o in ORDERS)) and not PAN.search((FIX / "orders_listing.html").read_text(encoding="utf-8"))
    assert without_pan("A Person EFZPKI858E and ABCDE1234F") .split() == ["A", "Person", "and"]


class Site:
    """SEBI's site, from memory."""
    def __init__(self, refuse=False):
        self.asked, self.refuse = [], refuse

    def fetch_url(self, url, name, json_api=False):
        from app.ingest.fetch import SourceRefused
        self.asked.append(url)
        if "EQUITY_L" in url:
            return b"SYMBOL,NAME OF COMPANY\nLELAVOIR,LE LAVOIR LTD\n"
        if "HomeAction" in url:
            return (FIX / "orders_listing.html").read_bytes()
        if self.refuse:
            raise SourceRefused("HTTP 530")
        return b"%PDF" if url.endswith(".pdf") else b'<iframe src="../web/?file=https://www.sebi.gov.in/sebi_data/x.pdf">'


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    s = sessionmaker(engine)()
    yield s
    s.close()


@pytest.fixture
def platform(tmp_path):
    p = build_platform("laptop", data_dir=str(tmp_path / "data"))
    yield p
    p.job_runner.shutdown()


def test_refresh_reads_a_few_orders_a_day_and_nothing_is_used_yet(db, monkeypatch):
    monkeypatch.setattr(so, "pdf_text", lambda raw: ORDERS[0]["text"])
    site = Site()
    out = so.refresh(db, site, limit=3)
    assert out == {"added": 25, "read": 3, "waiting": 22} and len(site.asked) == 2 + 1 + 3 * 2
    assert so.refresh(db, Site(), limit=0)["added"] == 0                        # listed once
    first = so.orders(db)[0]
    assert first["status"] == "proposed" and first["fields"]["order_type"] == "final" and first["fields"]["noticees"]
    assert db.query(Verdict).count() == db.query(Fingerprint).count() == db.query(SebiOrderReview).count() == 0


def test_a_refusal_stops_and_a_scan_without_text_waits_for_a_person(db, monkeypatch):
    from app.ingest.fetch import SourceRefused
    site = Site(refuse=True)
    with pytest.raises(SourceRefused):
        so.refresh(db, site)
    assert len(site.asked) == 4                                                            # not asked again
    monkeypatch.setattr(so, "pdf_text", lambda raw: "  ")
    so.refresh(db, Site(), limit=1)
    assert so.orders(db)[0]["status"] == "needs_manual"


def test_only_sebi_links_are_fetched(db):
    site = Site()
    for url in ("https://example.com/www.sebi.gov.in/x", "file:///C:/x", "https://www.sebi.gov.in.example.com/x"):
        with pytest.raises(ValueError):
            so.add_link(db, url, site)
    assert site.asked == []


def test_yearly_summary():

    rows = [("ORDER NUMBER", "ORDER DATE", "CASE NAME", "ENTITIES", "DIRECTIONS", "Type of Order"),
            ("WTM/1/2021", "44204", "Examplia Commercial Limited", "1. Mr. Corino Bela ABCPE1234K 2. Testo Pvt Ltd", "circular trades, circular trading, circular trading", "Final order"),
            ("WTM/2/2021", "44204", "Examplia Limited", "A Trust", "", "exemption order"), ("WTM/3/2021", "44204", "Some Person", "Some Person", "", "Final order")]
    strings = [v for r in rows for v in r]
    xml = "".join(f'<row>{"".join(f"""<c r="{k}{i}" t="s"><v>{strings.index(v)}</v></c>""" if not v.isdigit() else f"""<c r="{k}{i}"><v>{v}</v></c>""" for k, v in zip("ABCDEF", r))}</row>'
                  for i, r in enumerate(rows, 1))
    ns, buf = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"', io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>{"".join(f"<si><t>{s}</t></si>" for s in strings)}</sst>')
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{xml}</sheetData></worksheet>")
    (only,) = so.parse_yearly(buf.getvalue(), "u")
    assert only["order_date"] == date(2021, 1, 8) and only["fields"]["kind"] == "circular trading"
    assert only["fields"]["noticees"] == ["Mr. Corino Bela", "Testo Pvt Ltd"]


# ── decisions, library and daily matching on a small market ──────────────────
DAYS = [d.date() for d in pd.bdate_range("2026-05-04", periods=150)]
PUMPED = {"OLDCASE": 40, "NEWCASE": 125}                           # first day of the run-up


def market(ms, days, names=24):
    rng = np.random.default_rng(11)
    symbols = [f"S{i:02d}" for i in range(names)] + list(PUMPED)
    close = {s: 50.0 + 10 * i for i, s in enumerate(symbols)}
    engine = NormalityEngine()
    for n, day in enumerate(days):
        rows = []
        for s in symbols:
            k = n - PUMPED.get(s, 10**6)
            up, vol = (0.045, 8.0) if 8 <= k < 25 else (-0.05, 3.0) if 25 <= k < 35 else (0.0, 5.0) if 0 <= k < 8 else (0.0, 1.0)
            close[s] *= 1 + up + rng.normal() * 0.004
            volume = 10_000 * vol * np.exp(rng.normal() * 0.15)
            rows.append({"symbol": s, "close": close[s], "high": close[s] * 1.01, "low": close[s] * 0.99, "volume": volume, "turnover": volume * close[s],
                         "delivery_pct": 50 + rng.normal() * 2 + (25 if 0 <= k < 8 else -25 if 12 <= k < 35 else 0)})
        df = pd.DataFrame(rows)
        ms.write("cm_bhavcopy", day, df.drop(columns="delivery_pct"))
        ms.write("delivery", day, df[["symbol", "delivery_pct", "close", "volume"]].assign(series="EQ", turnover_lacs=df["turnover"] / 1e5))
        dd = normality_service.build_day_data(ms, day)
        ms.write("residuals", day, normality_service.residual_frame(engine.step(dd), dd.close))


def add_alert(db, symbol, day, pattern="pump_lifecycle"):
    inst = db.query(Instrument).filter_by(symbol=symbol).first()
    if inst is None:
        inst = Instrument(id=str(uuid.uuid4()), symbol=symbol, exchange="NSE", instrument_type=InstrumentType.EQUITY, source="eod_daily")
        db.add(inst)
        db.flush()
    at = datetime.combine(day, datetime.min.time())
    a = Alert(instrument_id=inst.id, pattern_type=pattern, severity="high", score=0.7, accounts_involved=[], window_start=at, window_end=at, event_date=day,
              status="open", escalated_to_sebi=False, source="eod_daily", explanation="x", detected_at=at)
    db.add(a)
    db.commit()
    return a


def add_order(db, n=1):
    o = SebiOrder(url=f"https://www.sebi.gov.in/{n}", title="Final Order in the matter of Oldcase Widgets Limited", order_date=DAYS[100], status="proposed", fields={})
    db.add(o)
    db.commit()
    return o.id


FIELDS = {"order_ref": "WTM/1", "order_type": "final", "outcome": "confirmed", "company": "Oldcase Widgets Limited", "symbol": "oldcase",
          "period_start": DAYS[40].isoformat(), "period_end": DAYS[70].isoformat(), "kind": "pump and dump", "noticees": ["Mr. Corino Bela", "Testo Pvt Ltd"]}


def test_a_confirmed_order_gives_verdicts_links_and_a_case_that_matches_a_new_pump(platform, db, monkeypatch):
    ms, day = platform.market_store, DAYS[-1]
    market(ms, DAYS)
    old, new, order = add_alert(db, "OLDCASE", DAYS[55]), add_alert(db, "NEWCASE", day), add_order(db)
    assert [m["alert_id"] for m in so.preview(db, order, FIELDS)["matched"]] == [old.id] and db.query(Verdict).count() == 0
    assert so.decide(platform, db, order, True, FIELDS, "Reviewer") == {"verdicts": 1}
    v = db.query(Verdict).one()
    assert (v.alert_id, v.source, v.label, v.weight) == (old.id, "sebi_order", "confirmed_manipulation", 3.0)
    assert {x["hub"] for x in platform.graph_store.links(["O:WTM/1", "S:OLDCASE"])} == {"O:WTM/1", "S:OLDCASE"}
    with pytest.raises(ValueError, match="already decided"):
        so.decide(platform, db, order, False, {}, "Reviewer")

    case = db.query(Fingerprint).one()                                # the SEBI verdict doesn't add the same case twice
    assert (case.ref, case.status) == (f"sebi:{order}", "confirmed") and len(case.data["seq"]) > 30
    found, summary = fp.run_day(platform, db, day)
    assert found["NEWCASE"] > 0.4 and summary["cases"] == 1 and summary["top"][0]["symbol"] == "NEWCASE"
    assert "SEBI order WTM/1" in summary["top"][0]["reason"] and "no entity overlap" in summary["top"][0]["reason"]
    assert found["NEWCASE"] > 2 * max([0.0, *(v for s, v in found.items() if s.startswith("S"))])

    from app.platform import profile
    from app.services import context_service
    monkeypatch.setattr(profile, "_shared", platform)
    assert "SEBI order WTM/1" in context_service.CHECKS["fingerprint"](platform, "NEWCASE", day, False)[1]
    assert context_service.CHECKS["sebi"](platform, "OLDCASE", day, False)[0] == "warn"
    shown = fp.resembles(db, "NEWCASE", day)
    assert shown["matches"][0]["case_ref"] == case.ref and shown["own"] and shown["matches"][0]["path"]

    before = {c.name: getattr(case, c.name) for c in Fingerprint.__table__.columns}
    monkeypatch.setattr(network_service, "refuse_in_market_hours", lambda *a: None)
    fp.rebuild(platform, db)
    again = db.query(Fingerprint).one()
    assert {c.name: getattr(again, c.name) for c in Fingerprint.__table__.columns} == before
    db.query(SebiOrderReview).one().reviewer = "someone else"
    with pytest.raises(VerdictImmutable):
        db.commit()


def test_prices_of_old_cases_stay_out_of_the_daily_data(platform, db, monkeypatch):
    monkeypatch.setattr(network_service, "refuse_in_market_hours", lambda *a: None)
    order = add_order(db)
    so.decide(platform, db, order, True, FIELDS, "Reviewer")
    assert db.query(Fingerprint).one().status == "needs_prices"

    def backfill(store, start, end, sources, fetcher):
        assert start == DAYS[40] - fp.AROUND and end == DAYS[70] + fp.AROUND and sources == ["cm_bhavcopy", "delivery"]
        ms = store.market_store
        market(ms, DAYS[:110])
        for d in DAYS[50:60]:                                         # moved to the trade-to-trade series
            cm = ms.read("cm_bhavcopy", d, d)
            ms.write("cm_bhavcopy", d, cm[cm["symbol"] != "OLDCASE"])
        return {}
    monkeypatch.setattr("app.ingest.backfill.run_backfill", backfill)
    assert fp.fetch_prices(platform, db, f"sebi:{order}")["status"] == "confirmed"
    assert len(db.query(Fingerprint).one().data["seq"]) == sum(DAYS[40] <= d <= DAYS[70] + fp.AROUND for d in DAYS[:110])
    assert platform.market_store.dates("cm_bhavcopy") == []


def test_cleared_people_are_not_linked_and_hidden_names_are_not_saved(platform, db):
    with pytest.raises(ValueError, match="Presentation mode"):
        so.decide(platform, db, add_order(db, 2), True, {**FIELDS, "noticees": ["ENT-1234abcd"]}, "Reviewer")
    so.decide(platform, db, add_order(db), True, {**FIELDS, "outcome": "dismissed"}, "Reviewer")
    assert platform.graph_store.links(["O:WTM/1", "S:OLDCASE"]) == [] and db.query(Fingerprint).count() == 0
    bse = add_order(db, 3)
    so.decide(platform, db, bse, True, {**FIELDS, "symbol": ""}, "Reviewer")
    assert db.query(Fingerprint).one().status == "no_price_data"
    assert {"Mr. Corino Bela", "Oldcase Widgets Limited"} <= so.hidden_names(db)


def test_weights_are_learned_from_30_verdicts_and_logged(platform, db):
    inst = add_alert(db, "X", DAYS[0]).instrument_id
    rng = np.random.default_rng(2)
    for i in range(30):
        y = i % 2
        platform.market_store.write(fp.DATASET, DAYS[i], pd.DataFrame([{"symbol": "X", "rank": 1, "shape": float(rng.random()), "profile": None,
                                                                      "rotation": None, "entities": 0.9 * y + 0.05}]))
        db.add(Case(alert_id=f"a{i}", features=[], feature_names=[], context={}, label="confirmed_manipulation" if y else "false_positive", weight=1.0,
                    pattern_type="p", instrument_id=inst, event_date=DAYS[i + 1], verdict_id="v"))
        db.commit()
        learned = fp.learn_weights(platform, db)
        assert (learned is None) == (i < 29)
    assert learned["entities"] > learned["shape"] and fp.weights(db) == learned
    assert db.query(KbVersion).filter_by(event_type=fp.EVENT).one().payload["verdicts"] == 30
    assert fp.learn_weights(platform, db) is None                     # nothing new
