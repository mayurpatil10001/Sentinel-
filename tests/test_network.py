"""Public entity network (NIRIKSHAK_JKL_SPEC Phase J): names, clusters, proximity, replay, and where data may come from."""
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.db.models import Base, EntityMention, EntityResolutionEvent, NetworkCluster, VerdictImmutable
from app.ingest import disclosures
from app.nirikshak_ai.network import clusters as cl
from app.nirikshak_ai.network.names import AUTO_MERGE, REVIEW, normalise, similarity
from app.platform.profile import build_platform
from app.services import network_service as net

ROOT = Path(__file__).resolve().parents[1]
FRI = date(2026, 11, 27)
EVENING = datetime(2026, 11, 27, 18, 0)
RING = ["Mohammed Rafiq", "Laxmi Traders", "Sanjay Vora", "Pinnacle Finvest Pvt Ltd", "Dinesh Solanki", "Orbit Holdings LLP"]


def sim(a, b):
    return similarity(normalise(a), normalise(b))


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


def deals(platform, rows):
    """rows: (days before FRI, symbol, client, side)"""
    df = pd.DataFrame([{"day": FRI - timedelta(days=d), "symbol": s, "security_name": s, "client_name": c, "side": side,
                        "quantity": 1000, "price": 10.0} for d, s, c, side in rows])
    for day, part in df.groupby("day"):
        platform.market_store.write("bulk_deals", day, part.drop(columns="day").reset_index(drop=True))


def ring_deals():
    """Six accounts passing four illiquid stocks around, among ordinary clients who trade one or two stocks."""
    rows = [(21 * s + 2 * turn, f"THIN{s}", c, "BUY" if (i + turn) % 2 else "SELL")
            for s in range(4) for turn in (0, 1) for i, c in enumerate(RING)]
    return rows + [(i % 9 * 7, f"LARGE{(i + k) % 11}", f"Client{chr(65 + i)} Person{chr(90 - i)}", "BUY") for i in range(20) for k in (0, 3)]


# ── names ────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("a, b", [
    ("ABC Investments Pvt. Ltd.", "ABC INVESTMENT PRIVATE LIMITED"), ("Mohd Rafiq", "MOHAMMED RAFIQ"),
    ("JUNOMONETA FINSOL L.L.P.", "Junomoneta Finsol LLP"), ("Mr. A. K. Shah", "A K SHAH"), ("Laxmi Traders", "LAKSHMI TRADING")])
def test_spelling_and_suffix_variants_merge(a, b):
    assert sim(a, b) >= AUTO_MERGE


def test_a_person_and_their_huf_wait_for_review_and_strangers_stay_apart():
    assert REVIEW <= sim("RAVI KUMAR", "RAVI KUMAR HUF") < AUTO_MERGE
    assert sim("Rakesh Jain", "Rajesh Jain") < REVIEW


def test_merges_are_logged_reversible_and_replayable(db):
    names = ("RAMESHCHANDRA GOVINDRAM AGARWAL", "RAMESHCHANDRA GOVINDRAM AGARWAL M", "Mohd Rafiq", "MOHAMMED RAFIQ")
    ids = net.add_names(db, [(n, "bulk_deals", FRI) for n in names])
    entity = lambda n: db.get(EntityMention, ids[n]).entity_id
    assert entity("Mohd Rafiq") == entity("MOHAMMED RAFIQ") and entity(names[0]) != entity(names[1])
    pair = net.reviews(db)[0]
    net.decide(db, pair["a"], pair["b"], True, "analyst")
    assert entity(names[0]) == entity(names[1]) and net.reviews(db) == []
    for m in net.merges(db):
        net.undo_merge(db, m["event"], "analyst")
    db.expire_all()
    assert len({entity(n) for n in ids}) == 4
    with pytest.raises(ValueError):
        net.undo_merge(db, 2, "analyst")
    before = {m.id: m.entity_id for m in db.query(EntityMention)}
    db.query(EntityMention).update({"entity_id": 0})
    net.replay_entities(db)
    db.expire_all()
    assert {m.id: m.entity_id for m in db.query(EntityMention)} == before
    db.delete(db.query(EntityResolutionEvent).first())
    with pytest.raises(VerdictImmutable):
        db.flush()
    db.rollback()


def test_kept_separate_is_not_asked_again(db):
    net.add_names(db, [("RAMESHCHANDRA GOVINDRAM AGARWAL", "sast", FRI), ("RAMESHCHANDRA GOVINDRAM AGARWAL M", "sast", FRI)])
    pair = net.reviews(db)[0]
    net.decide(db, pair["a"], pair["b"], False, "analyst")
    assert net.reviews(db) == []


# ── clusters and proximity ───────────────────────────────────────────────────
def test_planted_ring_is_the_top_cluster_and_its_stocks_are_closest(platform, db):
    deals(platform, ring_deals())
    out = net.rebuild(platform, db, EVENING)
    top = out["top_clusters"][0]
    assert sorted(top["names"]) == sorted(RING) and top["stock_names"] == [f"THIN{i}" for i in range(4)]
    best = sorted(out["proximity"], key=out["proximity"].get, reverse=True)[:4]
    assert sorted(best) == top["stock_names"]


def test_daily_updates_and_a_rebuild_give_the_same_graph(platform, db):
    deals(platform, ring_deals())
    snapshot = lambda: ([(c.data, c.score) for c in db.query(NetworkCluster).order_by(NetworkCluster.score.desc(), NetworkCluster.id)],
                        platform.graph_store.links([f"S:THIN{i}" for i in range(4)]), platform.market_store.read("network_proximity").to_dict("records"))
    for d in platform.market_store.dates("bulk_deals"):
        net.run_day(platform, db, d)
    daily = snapshot()
    net.rebuild(platform, db, EVENING)
    assert snapshot() == daily and daily[0]


def test_rebuild_refuses_during_market_hours(platform, db):
    with pytest.raises(RuntimeError, match="market hours"):
        net.rebuild(platform, db, datetime(2026, 11, 27, 11, 0))


def test_a_late_rerun_of_an_old_day_changes_nothing(platform, db):
    deals(platform, ring_deals())
    net.rebuild(platform, db, EVENING)
    before = [c.data for c in db.query(NetworkCluster)]
    net.run_day(platform, db, FRI - timedelta(days=30))
    assert [c.data for c in db.query(NetworkCluster)] == before


def test_everyday_traders_stay_in_the_graph_but_weigh_little():
    edges = cl.planted_ring(FRI)
    members = {e["entity"] for e in edges}
    size = lambda everyday: cl.find(edges, FRI, everyday=everyday)[0]["size"]
    assert size(frozenset()) == 6
    everyday = cl.find(edges, FRI, everyday=frozenset(members))
    assert not everyday or everyday[0]["size"] == pytest.approx(0.6)


def test_sebi_named_entities_raise_their_stocks(platform, db):
    deals(platform, [(3, "ABC", "Named Person", "BUY"), (3, "XYZ", "Other Client", "BUY")])
    net.add_order(platform, db, "WTM/1", FRI - timedelta(days=400), ["Named Person", "Second Noticee"], ["OLD"], "https://www.sebi.gov.in/x")
    prox = net.run_day(platform, db, FRI)["proximity"]
    assert prox["ABC"] > 0 and "XYZ" not in prox
    link = [x for x in net.neighbourhood(platform, db, "S:OLD")["links"]][0]
    assert link["type"] == cl.ORDER and "sebi.gov.in" in link["doc"]


# ── disclosures ──────────────────────────────────────────────────────────────
XBRL = """<in-bse-shp:NameOfTheShareholder contextRef="D_IndividualsOrHUF_Context1">Example Promoter</in-bse-shp:NameOfTheShareholder>
<in-bse-shp:TypeOfPromoterShareholding contextRef="D_IndividualsOrHUF_Context1">Promoter</in-bse-shp:TypeOfPromoterShareholding>
<in-bse-shp:PermanentAccountNumberOfShareholder contextRef="D_IndividualsOrHUF_Context1">ABCDE1234F</in-bse-shp:PermanentAccountNumberOfShareholder>
<in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares contextRef="IndividualsOrHUF_Context1" unitRef="pure" decimals="4">0.1204</in-bse-shp:ShareholdingAsAPercentageOfTotalNumberOfShares>
<in-bse-shp:NameOfTheShareholder contextRef="D_Small_Context2">Small Holder</in-bse-shp:NameOfTheShareholder>"""


def test_holders_are_read_once_and_tax_ids_never_reach_the_disk(platform):
    class Fetcher:
        calls = 0

        def fetch_url(self, url, name, json_api=False):
            self.calls += 1
            return XBRL.encode()
    platform.market_store.write("shareholding_filings", FRI, pd.DataFrame(
        [{"symbol": "ABC", "isin": "I", "quarter_end": "2026-09-30", "promoter_pct": 12.0, "public_pct": 88.0, "record_id": "1", "xbrl_url": "https://x/1.xml"}]))
    f = Fetcher()
    assert disclosures.ingest_holders(platform, FRI, 5, f) == 1
    assert disclosures.ingest_holders(platform, FRI + timedelta(days=3), 5, f) == 0 and f.calls == 1
    rows = platform.market_store.read("shareholders").to_dict("records")
    assert [(r["holder_name"], r["promoter"], round(r["pct"], 2)) for r in rows] == [("Example Promoter", True, 12.04)]
    assert not any(b"ABCDE1234F" in p.read_bytes() for p in Path(platform.data_dir).rglob("*") if p.is_file())


def test_only_exchange_and_sebi_hosts_are_ever_read():
    """Guardrail 1: no social media, people search, phone/address or MCA data."""
    hosts = {h for f in [*(ROOT / "app" / "ingest").rglob("*.py"), *(ROOT / "app" / "services").glob("*.py"), *(ROOT / "config").glob("*.yaml")]
             for h in re.findall(r"https?://([\w.-]+)", f.read_text(encoding="utf-8"))}
    allowed = re.compile(r"(^|\.)(nseindia\.com|nseindia\.in|sebi\.gov\.in|bseindia\.com|niftyindices\.com|msci\.com|fyers\.in)$|^(localhost|127\.0\.0\.1)")
    assert {h for h in hosts if not allowed.search(h)} == set()
