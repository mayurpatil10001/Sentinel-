"""Review Queue context checks, and the Model Lab counters (2026-12-04)."""
import json
import os
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from app.services import context_service as cs
from app.services import daily_service

DAY = date(2026, 12, 2)          # a Wednesday


def _ann(when, desc):
    return {"an_dt": when, "desc": desc}


@pytest.fixture
def nse(monkeypatch, tmp_path):
    """Recorded answers instead of NSE: {part of the URL: rows}; `calls` counts the requests."""
    state = SimpleNamespace(answers={}, calls=[], platform=SimpleNamespace(data_dir=tmp_path))

    def request(url, json_api):
        state.calls.append(url)
        return json.dumps(next(v for k, v in state.answers.items() if k in url)).encode()
    monkeypatch.setattr(cs, "_request", request)
    return state


def test_news_explains_only_when_it_came_first(nse):
    nse.answers["announcements"] = [_ann("01-Dec-2026 18:00:00", "Acquisition"), _ann("01-Dec-2026 19:00:00", "General Updates")]
    assert cs._news(nse.platform, "M&M", DAY, False)[0] == "ok"
    assert "symbol=M%26M&" in nse.calls[0]
    nse.answers["announcements"] = [_ann("02-Dec-2026 20:00:00", "Acquisition")]
    status, text, _ = cs._news(nse.platform, "LATE", DAY, False)
    assert status == "warn" and "only after the event" in text


def test_downloads_are_cached_and_a_refusal_pauses_them(nse, monkeypatch):
    nse.answers["announcements"] = []
    for _ in range(3):
        cs._news(nse.platform, "SBIN", DAY, False)
    assert len(nse.calls) == 1
    old = (datetime.now() - timedelta(hours=7)).timestamp()
    saved = next((nse.platform.data_dir / "raw" / "context").iterdir())
    os.utime(saved, (old, old))
    today = date.today()                              # window still open + older than 6 h: asked again
    cs._download(nse.platform, saved.name, "x/announcements", today + timedelta(days=1))
    assert len(nse.calls) == 2

    def refuse(url, json_api):
        nse.calls.append(url)
        raise ConnectionError("403")
    monkeypatch.setattr(cs, "_request", refuse)
    for s in ("A", "B", "C"):
        with pytest.raises(ConnectionError):
            cs._news(nse.platform, s, DAY, False)
    assert len(nse.calls) == 3                        # B and C didn't ask


def _c(key, status, text="t."):
    return {"key": key, "label": key, "status": status, "text": text, "source": "s"}


def test_suggestion_needs_an_explanation_that_fits_the_pattern():
    s = lambda pattern, *checks: cs._suggest(pattern, list(checks), False)
    assert s("volume_spike", _c("news", "ok", "Results."), _c("market", "warn")) == "Suggested: likely innocent because: Results."
    assert s("volume_spike", _c("news", "ok"), _c("surveillance", "warn")).startswith("No innocent suggestion. Look at: surveillance")
    assert s("bulk_deal_roundtrip", _c("news", "ok")).startswith("No innocent")          # news doesn't explain a round trip
    assert s("bulk_deal_roundtrip", _c("traders", "ok"), _c("delivery", "warn")).startswith("Suggested: likely innocent because")
    assert s("price_anomaly", _c("surveillance", "ok"), _c("delivery", "ok")).startswith("No innocent")


def test_a_failed_check_never_breaks_the_panel(memory_db):
    from app.alerts.manager import create_or_update_alert
    from app.db.models import Instrument, InstrumentType, Verdict
    db = memory_db()
    inst = Instrument(symbol="SBIN", exchange="NSE", instrument_type=InstrumentType.EQUITY, source="live_fyers")
    db.add(inst)
    db.commit()
    t = datetime(2026, 12, 2, 5)
    a, _ = create_or_update_alert(db, inst, "volume_spike", 0.8, "high", [], t, t, "x", event_date=DAY, source="live_fyers")
    out = cs.context(db, a.id)                        # no stored data, no network
    assert [c["key"] for c in out["checks"]] == list(cs.LABELS) and {c["status"] for c in out["checks"]} == {"none"}
    assert out["suggestion"].startswith("No innocent") and db.query(Verdict).count() == 0
    db.close()


def test_model_lab_shows_the_days_cases_and_relabels_pre_fix_promotions(monkeypatch):
    brief = lambda day, scored, n, decision="promoted": {"day": day, "decision": decision, "cases": [{}] * n,
                                                         "drift": {"instruments_scored": scored}}
    stored = {daily_service.LAB: [{"day": "2026-12-03", "decision": "promoted", "cases_today": 0},
                                  {"day": "2026-12-04", "decision": "promoted", "cases_today": 7}],
              daily_service.BRIEFING: [brief("2026-12-03", 0, 20), brief("2026-12-04", 900, 18),
                                       brief("2026-12-04", None, 0, "skipped")], daily_service.EVENTS: []}
    monkeypatch.setattr(daily_service, "_recent", lambda p, name, n: stored[name][-n:])
    p = SimpleNamespace(model_store=SimpleNamespace(versions=lambda n: [1, 2], load=lambda n: None))
    lab = daily_service.model_lab(p)
    assert [(d["decision"], d["cases"]) for d in lab["days"]] == [("promoted (pre-fix, not evaluable)", 20), ("promoted", 18)]
    assert lab["model_versions"] == 2


# ── index rebalance days ──────────────────────────────────────────────────────
TODAY = date(2026, 12, 4)
PDFS = {"rep.pdf": "effective from December 1, 2026 (close of November\n30, 2026).\nSr. No. Company Name Symbol\n"
                   "1 Wipro Ltd. WIPRO\n2 3M India Ltd. 3MINDIA\n",
        "ir_dates.pdf": "Announcement date: February 09, 2027 \no  Effective date: March 01, 2027",
        "MSCI_Nov26_QIRPR.pdf": "All changes will be implemented as of the close of November 30, 2026."}


class Official:
    """Recorded answers of NSE and MSCI; `down` = text in the URLs that refuse."""
    def __init__(self, down="nothing refuses"):
        self.down, self.urls = down, []

    def fetch(self, source, day):
        from app.ingest.fetch import SourceRefused
        url = source.url(day)
        self.urls.append(url)
        if self.down in url:
            raise SourceRefused("HTTP 403")
        if "press-release" in url:
            row = lambda body, f: {"content": {"title": "NSE Indices", "body": body,
                                               "field_file_attachement": {"url": f"https://elsewhere.example/web/{f}"}}}
            return json.dumps([row("Replacements in indices w.e.f. December 1, 2026", "rep.pdf"),
                               row("Inclusion in Nifty IPO index w.e.f. December 1, 2026", "ipo.pdf")]).encode()
        name = url.rsplit("/", 1)[1]
        return name.encode() if name in PDFS else None


@pytest.fixture
def notices(monkeypatch):
    from app.ingest import rebalances
    monkeypatch.setattr(rebalances, "_text", lambda raw: PDFS[raw.decode()])
    return rebalances


def test_rebalance_days_come_from_the_notices_once_a_month(notices, tmp_path):
    f = Official()
    notices.refresh(tmp_path, f, TODAY)
    got = {(c["source"], c["day"]): c for c in notices.load(tmp_path)["changes"]}
    assert set(got) == {("nse_indices", "2026-11-30"), ("msci", "2026-11-30"), ("msci", "2027-02-26")}
    nse = got["nse_indices", "2026-11-30"]
    assert nse["symbols"] == ["3MINDIA", "WIPRO"] and nse["url"] == "https://nsearchives.nseindia.com/web/rep.pdf"
    asked = len(f.urls)
    notices.refresh(tmp_path, f, TODAY + timedelta(days=29))
    assert len(f.urls) == asked                                            # still fresh
    notices.refresh(tmp_path, f, TODAY + timedelta(days=30))
    assert len(f.urls) > asked and len(notices.load(tmp_path)["changes"]) == 3


def test_a_refused_source_stays_not_checked(notices, tmp_path):
    p, day = SimpleNamespace(data_dir=tmp_path), date(2026, 11, 30)
    assert cs._rebalances(p, "WIPRO", day, True)[:2] == ([], ["NIFTY index changes: not checked.", "MSCI reviews: not checked."])
    f = Official(down="nseindia")
    notices.refresh(tmp_path, f, TODAY)
    found, notes, urls = cs._rebalances(p, "WIPRO", day, True)
    assert found == ["MSCI index review day"] and notes == ["NIFTY index changes: not checked."] and "msci.com" in urls[0]
    asked = len(f.urls)
    notices.refresh(tmp_path, f, TODAY)
    assert len(f.urls) == asked                                            # one try a day
    notices.refresh(tmp_path, Official(), TODAY + timedelta(days=1))
    assert len(cs._rebalances(p, "WIPRO", day, True)[0]) == 2
    assert cs._rebalances(p, "SBIN", day, False)[0] == []                   # not named, not in F&O


# ── everyday-trader list still incomplete ─────────────────────────────────────
@pytest.mark.parametrize("volume, days, status", [(10_000, 4, "unclear"), (10_001, 4, "ok"), (0, 4, "unclear"), (10_000, 20, "ok")])
def test_a_large_client_is_unclear_until_the_trader_list_is_complete(monkeypatch, volume, days, status):
    import pandas as pd
    from app.services import public_detection_service as pds
    all_days = [DAY - timedelta(days=i) for i in range(days)][::-1]
    deals = [{"day": d, "symbol": s, "client_name": "FAST LLP", "side": side, "quantity": 1000, "price": 10.0}
             for d in all_days for s in ("S1", "S2", "S3", "S4", "S5", "S6") for side in ("BUY", "SELL")]
    monkeypatch.setattr(pds, "_deals", lambda ms, day, seg: deals)
    ms = SimpleNamespace(dates=lambda n: all_days, read=lambda *a, **k: pd.DataFrame({"symbol": ["S1"], "volume": [volume]}))
    got, text, _ = cs._traders(SimpleNamespace(market_store=ms), "S1", DAY, False)
    assert got == status
    line = cs._suggest("bulk_deal_roundtrip", [_c("traders", got, text)], False)
    assert line.startswith("Unclear: trader list incomplete (4/20 days)" if status == "unclear" else "Suggested: likely innocent")
