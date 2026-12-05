"""Fixes from the 5 Dec screen review."""
from datetime import date

from app.db.models import EntityMention, EntityResolutionEvent
from app.services import network_service as ns

DAY = date(2026, 12, 4)


def test_a_person_and_their_huf_are_related_never_merged_and_old_merges_are_undone(memory_db):
    db = memory_db()
    ids = ns.add_names(db, [("ANIL RAMANAND AGARWAL", "bulk_deals", DAY), ("ANIL RAMANAND AGARWAL (HUF)", "bulk_deals", DAY)])
    person, huf = ids["ANIL RAMANAND AGARWAL"], ids["ANIL RAMANAND AGARWAL (HUF)"]
    assert db.get(EntityMention, huf).entity_id == huf and ns.merges(db) == [] and ns.reviews(db) == []
    link = ns.related_links(db, [person])
    assert [(x["a"], x["b"], x["type"]) for x in link] == [(f"E:{huf}", f"E:{person}", "huf_of")]

    # an old merge made while brackets hid the form
    m = ns.add_names(db, [("RAVI KUMAR (HUF)", "bulk_deals", DAY)])["RAVI KUMAR (HUF)"]
    p = ns.add_names(db, [("RAVI KUMAR", "bulk_deals", DAY)])["RAVI KUMAR"]
    db.get(EntityMention, m).legal_form = "none"
    db.query(EntityResolutionEvent).filter(EntityResolutionEvent.kind == "related").delete()
    db.add(EntityResolutionEvent(kind="auto_merge", payload={"mention": p, "into": m, "score": 1.0}, actor="engine"))
    db.commit()
    ns.replay_entities(db)
    assert db.get(EntityMention, p).entity_id == m
    assert ns.separate_legal_forms(db, "system") == [
        {"kept": "RAVI KUMAR (HUF)", "separated": "RAVI KUMAR", "type": "huf_of"}]
    assert db.get(EntityMention, p).entity_id == p and db.get(EntityMention, m).legal_form == "huf"
    assert ns.separate_legal_forms(db, "system") == []                                 # safe to repeat
    assert {e.kind: e.actor for e in db.query(EntityResolutionEvent).filter(EntityResolutionEvent.kind.in_(("unmerge", "related")))} == \
        {"unmerge": "system", "related": "system"}


def test_tight_two_sided_traders_in_four_stocks_are_market_makers_and_their_cluster_is_down_weighted():
    from app.detection.bulk_deal_roundtrip import normalise_client
    from app.nirikshak_ai.network import clusters as cl
    deal = lambda who, s, side, price: {"client_name": who, "symbol": s, "side": side, "quantity": 100, "price": price, "day": DAY}
    deals = [deal("MAKER LLP", s, side, 100 + (side == "SELL") * 0.3) for s in "ABCD" for side in ("BUY", "SELL")]
    deals += [deal("WIDE LLP", s, side, 100 + (side == "SELL") * 3) for s in "ABCD" for side in ("BUY", "SELL")]
    deals += [deal("THREE LLP", s, side, 100) for s in "ABC" for side in ("BUY", "SELL")]
    assert cl.market_makers(deals, normalise_client) == {normalise_client("MAKER LLP")}
    same = {f: 1.0 for f in cl.FEATURES}
    plain = cl.rank([{**same, "members": [1, 2, 3]}, {**same, "members": [4, 5, 6]}])
    ranked = cl.rank([{**same, "members": [1, 2, 3], "market_makers": True}, {**same, "members": [4, 5, 6]}])
    assert [c["members"] for c in ranked] == [[4, 5, 6], [1, 2, 3]]
    before = {tuple(c["members"]): c["score"] for c in plain}
    assert ranked[1]["score"] == round(before[(1, 2, 3)] * cl.EVERYDAY_WEIGHT, 4) and ranked[0]["score"] == before[(4, 5, 6)]


def test_near_misses_on_the_wrong_side_of_a_threshold_and_eod_basis_ones_are_not_logged(monkeypatch):
    from app.detection import near_miss
    from app.services import public_detection_service as pds
    with near_miss.capture() as buf:
        near_miss.record("vdd", "vdd_volume_z", -2.33, 3.0, DAY)          # wrong side
        near_miss.record("x", "neg_thr", -2.5, -3.0, DAY)                 # negative threshold, right side
        near_miss.record("x", "neg_thr2", 2.5, -3.0, DAY)
        near_miss.record("y", "pos_thr", 2.5, 3.0, DAY)
    assert [(b["threshold_name"], round(b["value"] / b["threshold_value"], 3)) for b in buf] == [("neg_thr", 0.833), ("pos_thr", 0.833)]
    stored = []
    monkeypatch.setattr("app.services.threshold_service.log_symbol_near_misses", lambda db, rows, source: stored.extend(rows) or len(rows))
    rows = [{"pattern_type": "basis_distortion"}, {"pattern_type": "volume_delivery_divergence"}]
    assert pds._store_near_misses(rows) == 1 and stored == [{"pattern_type": "volume_delivery_divergence"}]


def test_peer_groups_stay_between_20_and_80_members_even_when_most_stocks_are_uncorrelated():
    import numpy as np
    from app.nirikshak_ai.normality.peers import PeerGroups
    rng, n = np.random.default_rng(3), 400
    factor = np.repeat(np.arange(4), 25)                       # 100 stocks in 4 real groups, 300 that follow nothing
    pg = PeerGroups()
    idx = pg.ensure([f"S{i}" for i in range(n)], [None] * n)
    for _ in range(60):
        f = rng.normal(0, 0.02, 4)
        r = rng.normal(0, 0.01, n)
        r[:100] += f[factor]
        pg.update(idx, r)
    sizes = np.bincount(pg.group[pg.group >= 0])
    assert (pg.group >= 0).all() and sizes.min() >= 20 and sizes.max() <= 80
    for g in range(4):                                         # each real group stays together
        assert len(set(pg.group[:100][factor == g])) == 1


def test_champion_and_challenger_equal_at_the_shown_precision_are_not_evaluable():
    from app.nirikshak_ai.daily_loop import _same
    m = {"recall_champion": 0.45, "recall_challenger": 0.45, "recall_l3_champion": 0.35, "recall_l3_challenger": 0.35,
         "false_alert_champion": 0.03226, "false_alert_challenger": 0.03176}                  # the 4 Dec cycle: 0.032 both
    assert _same(m) and not _same({**m, "recall_challenger": 0.5}) and not _same({**m, "false_alert_challenger": 0.02})


def test_readiness_shows_both_cold_start_rules():
    from app.nirikshak_ai.models import readiness_text
    from app.services.ai_service import ai_label
    text = readiness_text(34, 0, 34, 30, 8)
    assert text == "34/30 verdicts · 0/8 confirmed · 34/8 false positive"
    assert ai_label(None, "insufficient_evidence", 34, 3, 30, text) == f"— ({text})"


def test_a_fall_in_delivery_is_a_warning_and_trade_for_trade_stocks_say_why():
    from datetime import timedelta
    from types import SimpleNamespace
    import pandas as pd
    from app.services.context_service import _delivery
    days = [DAY - timedelta(days=i) for i in range(8, -1, -1)]

    def store(series, pct_today):
        df = pd.DataFrame([{"date": d, "symbol": "X", "series": series, "delivery_pct": 50.0 if d != DAY else pct_today} for d in days])
        return SimpleNamespace(market_store=SimpleNamespace(dates=lambda name: days,
                                                            read=lambda name, a, b, columns=None: df[(df["date"] >= a) & (df["date"] <= b)]))
    assert _delivery(store("EQ", 45.0), "X", DAY, False)[:2] == ("warn", "Lower than usual: 45% delivered; usually 50%.")
    assert _delivery(store("EQ", 20.0), "X", DAY, False)[0] == "warn"
    assert _delivery(store("EQ", 55.0), "X", DAY, False)[0] == "ok"
    tft = "trade-for-trade settlement: 100% delivery is mandatory, so lower delivery is unusual"
    assert _delivery(store("BE", 80.0), "X", DAY, False)[:2] == ("warn", f"80% delivered; {tft}.")
    assert _delivery(store("BZ", 100.0), "X", DAY, False)[:2] == ("ok", f"100% delivered ({tft}).")


def test_large_axis_numbers_read_like_250M(qtbot):
    import pyqtgraph as pg
    from desktop import theme
    assert [theme.compact(v) for v in (2.5e8, 1.25e9, 45_000, 12.5)] == ["250M", "1.25B", "45K", "12.5"]
    p = pg.PlotWidget()
    qtbot.addWidget(p)
    theme.style_plot(p)
    axis = p.getPlotItem().getAxis("left")
    assert axis.tickStrings([0, 2.5e8, 5e8], 1, 2.5e8) == ["0", "250M", "500M"] and axis.tickStrings([0.5, 1.0], 1, 0.5) == ["0.5", "1.0"]


def _store(rows):
    from types import SimpleNamespace
    import pandas as pd
    df = pd.DataFrame([{"date": DAY, **r} for r in rows])
    return SimpleNamespace(dates=lambda name: [DAY], read=lambda name, a, b, columns=None: df)


def test_etfs_and_other_non_equity_are_out_of_scope_and_their_alerts_close_without_becoming_verdicts(memory_db):
    from datetime import datetime
    from types import SimpleNamespace
    from app.db.models import Alert, AlertStatusEvent, Instrument, InstrumentType, Verdict
    from app.services import review_fix_service, verdict_service
    from app.services.public_detection_service import out_of_scope
    ms = _store([{"symbol": "RELIANCE", "series": "EQ", "isin": "INE002A01018"}, {"symbol": "GOLDBEES", "series": "EQ", "isin": "INF204KB17I5"},
                 {"symbol": "JISLDVREQS", "series": "EQ", "isin": "IN9175A01010"}, {"symbol": "INDIGRID", "series": "IV", "isin": "INE219X23014"}])
    assert out_of_scope(ms, DAY) == {"GOLDBEES", "INDIGRID"}
    db = memory_db()
    for sym in ("RELIANCE", "GOLDBEES"):
        inst = Instrument(symbol=sym, exchange="NSE", instrument_type=InstrumentType.EQUITY, source="eod_daily")
        db.add(inst)
        db.flush()
        db.add(Alert(instrument_id=inst.id, pattern_type="l3_anomaly", severity="high", score=0.8, accounts_involved=[],
                     window_start=datetime(2026, 12, 4, 4), window_end=datetime(2026, 12, 4, 10), event_date=DAY,
                     status="open", escalated_to_sebi=False, source="eod_daily", explanation="x", detected_at=datetime(2026, 12, 4, 12)))
    db.commit()
    out = review_fix_service.close_out_of_scope(db, SimpleNamespace(market_store=ms))
    assert out["closed"] == 1 and out["labelled"] == 1 and out["alerts"][0].startswith("GOLDBEES")
    gold = db.query(Alert).join(Instrument).filter(Instrument.symbol == "GOLDBEES").one()
    ev = db.query(AlertStatusEvent).filter_by(alert_id=gold.id).one()
    assert gold.status == "closed" and (ev.kind, ev.outcome, ev.actor, ev.reason) == ("scope", "inconclusive", "system", "out of scope: ETF/non-equity")
    assert verdict_service.migrate_status_outcomes(db) == 0 and db.query(Verdict).count() == 0
    assert review_fix_service.close_out_of_scope(db, SimpleNamespace(market_store=ms))["closed"] == 0       # safe to repeat
    assert review_fix_service.cap_l3_severity(db) == 2 and {a.severity for a in db.query(Alert)} == {"medium"}
    assert review_fix_service.cap_l3_severity(db) == 0


def test_case_priority_is_a_rank_within_the_day_so_tied_fused_scores_come_apart():
    from app.nirikshak_ai.daily_loop import _rank_within_day
    case = lambda s, p, dets, z: {"symbol": s, "case_priority": p, "detectors": dets, "detector_scores": [0.9] * len(dets), "anomaly_z": z}
    cases = [case("A", 0.5, ["bulk"], None), case("B", 0.5, ["bulk"], 4.0), case("C", 0.5, ["bulk", "circuit"], None), case("D", 0.2, [], 3.1)]
    _rank_within_day(cases)
    got = {c["symbol"]: c["case_priority"] for c in cases}
    assert got["C"] == 1.0 and got["B"] > got["A"] > got["D"] == 0.0 and all(c["fused_score"] in (0.5, 0.2) for c in cases)
