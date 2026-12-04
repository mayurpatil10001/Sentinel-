"""
tests/test_desktop_phase2a.py
=============================
Phase 2a desktop views: Home, Alerts (table, detail, status change, draft
SAR), Watchlist (Scan now) and the Fyers login dialog. Skipped without
PySide6 / pytest-qt.

Honesty checks ported here: Rule Score (not ML), "—" for the ML column, no
PFUTP clause text outside the SAR export, synthetic rows labelled SAMPLE DATA.
"""
import uuid
from datetime import datetime, timedelta

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

import desktop.main_window as mw  # noqa: E402
from app.db.models import Alert, Instrument, InstrumentType, ScanRun  # noqa: E402
from desktop.settings import Settings  # noqa: E402

NOW = datetime(2026, 11, 20, 5, 0)


@pytest.fixture
def seeded(memory_db):
    db = memory_db()
    rel = Instrument(id=str(uuid.uuid4()), symbol="RELIANCE", exchange="NSE",
                     instrument_type=InstrumentType.EQUITY, source="live_fyers",
                     avg_daily_volume_30d=5_000_000)
    demo = Instrument(id=str(uuid.uuid4()), symbol="DEMOCO", exchange="NSE",
                      instrument_type=InstrumentType.PENNY_STOCK, source="synthetic_demo")
    db.add_all([rel, demo])
    db.flush()

    def alert(inst, pattern, sev, score, source):
        return Alert(instrument_id=inst.id, pattern_type=pattern, severity=sev, score=score,
                     accounts_involved=["ACC1"], window_start=NOW, window_end=NOW + timedelta(hours=6),
                     event_date=NOW.date(), explanation=f"{pattern} on {inst.symbol}: z=4.1 vs baseline.",
                     status="open", escalated_to_sebi=False, source=source, detected_at=NOW,
                     score_method="rule_only")

    live = alert(rel, "volume_spike", "high", 0.72, "live_fyers")
    fake = alert(demo, "coordinated_pump", "critical", 0.91, "synthetic_demo")
    db.add_all([live, fake])
    db.add_all([
        ScanRun(started_at=NOW - timedelta(hours=2), finished_at=NOW - timedelta(hours=2), mode="manual",
                status="ok", symbols_scanned=10, symbols_failed=0, detections=2, alerts_created=1,
                alerts_updated=1),
        ScanRun(started_at=NOW - timedelta(hours=1), finished_at=NOW - timedelta(hours=1), mode="manual",
                status="ok", symbols_scanned=10, symbols_failed=0, detections=3, alerts_created=2,
                alerts_updated=1),
    ])
    db.commit()
    ids = {"live": live.id, "demo": fake.id}
    db.close()
    return memory_db, ids


def _status(mode="live"):
    return {"mode": mode, "db_path": ":memory:",
            "scheduler": {"running": False, "state": "stopped", "other_process": False,
                          "message": "Scheduler stopped"},
            "last_scan": {}, "fyers": {"token_valid": False, "token_date": None, "error": None}}


@pytest.fixture
def window(qtbot, seeded, error_dialogs):
    def _make(mode="live"):
        w = mw.MainWindow(Settings(mode=mode), status_fn=lambda: _status(mode))
        qtbot.addWidget(w)
        w.show()
        return w
    return _make


def _cells(view, model):
    return [model.data(model.index(r, c)) for r in range(model.rowCount()) for c in range(model.columnCount())]


# ── Home ──────────────────────────────────────────────────────────────────────

def test_home_tiles_chart_and_priority_live_mode(window, qtbot, error_dialogs):
    w = window()
    home = w.views["home"]
    qtbot.waitUntil(lambda: home.tile_open.value.text() == "1")      # demo row excluded
    assert "1 high" in home.tile_open.sub.text()
    assert home.sev_mix.counts == {"critical": 0, "high": 1, "medium": 0, "low": 0}
    assert home.tile_reviewed.value.text() == "0" and home.tile_reviewed.unit.text() == "/ 20"
    assert home.tile_ai.value.text() == "0" and "patterns active" in home.tile_ai.unit.text()
    assert "learned from 0 verdicts" in home.tile_ai.sub.text()
    assert home.tile_fresh.value.text() == "none"
    assert len(home.focus_cards) == 1 and home.review_button.text() == "Start review (1)"   # top cases, as cards
    assert home.chart.points == {"detections": [2, 3], "alerts_created": [1, 2]}  # oldest first
    assert not home.demo_banner.isVisible()
    assert "not a finding of manipulation" in home.banner.text()
    from PySide6.QtCore import QPoint, Qt
    qtbot.mouseClick(home.tile_reviewed, Qt.LeftButton, pos=QPoint(5, 5))
    assert w.stack.currentWidget() is w.views["review"]
    qtbot.waitUntil(lambda: w.views["review"].counts.text() != "", timeout=20000)   # its load finished
    assert error_dialogs == []


def test_home_demo_mode_labels_sample_data(window, qtbot):
    w = window("demo")
    home = w.views["home"]
    qtbot.waitUntil(lambda: home.tile_open.value.text() == "2")
    assert home.demo_banner.isVisible()
    from PySide6.QtWidgets import QLabel
    qtbot.waitUntil(lambda: len(home.focus_cards) == 2)
    assert any(lab.text() == "SAMPLE DATA" for c in home.focus_cards for lab in c.findChildren(QLabel))


def test_home_double_click_opens_alert(window, qtbot, seeded):
    _, ids = seeded
    w = window()
    home = w.views["home"]
    qtbot.waitUntil(lambda: len(getattr(home, "focus_cards", [])) == 1)
    home.focus_cards[0].open_button.click()
    alerts = w.views["alerts"]
    qtbot.waitUntil(lambda: alerts.detail.alert is not None)
    assert w.stack.currentWidget() is alerts
    assert alerts.detail.alert["id"] == ids["live"]


# ── Alerts ────────────────────────────────────────────────────────────────────

def _alerts(w, qtbot, rows=1):
    w.go_to("alerts")
    view = w.views["alerts"]
    qtbot.waitUntil(lambda: view.model.rowCount() == rows)
    return view


def test_alerts_table_filters_and_detail(window, qtbot):
    w = window()
    view = _alerts(w, qtbot)
    view.severity.setCurrentText("critical")
    assert view.proxy.rowCount() == 0
    view.severity.setCurrentIndex(0)
    view.search.setText("reliance")
    assert view.proxy.rowCount() == 1

    view.table.selectRow(0)
    d = view.detail
    assert "RELIANCE" in d.title.text()
    assert "Rule Score: 0.7200" in d.scores.text()
    assert "ML score: —" in d.scores.text() and "rule only — no ML model" in d.scores.text()
    assert "statistical outlier" in " ".join(_cells(view.table, view.model)).lower()


def test_alerts_never_show_pfutp_clause_text(window, qtbot):
    w = window()
    view = _alerts(w, qtbot)
    view.table.selectRow(0)
    shown = " ".join(str(c) for c in _cells(view.table, view.model)) + view.detail.explanation.toPlainText() \
        + view.detail.meta.text() + view.detail.scores.text()
    for forbidden in ("4(2)", "Regulation 3", "Regulation 4", "ML Confidence"):
        assert forbidden not in shown


def test_alerts_demo_rows_labelled_sample_data(window, qtbot):
    w = window("demo")
    view = _alerts(w, qtbot, rows=2)
    cells = [str(c) for c in _cells(view.table, view.model)]
    from desktop.models.table_model import MARK_ROLE
    marks = [view.model.data(view.model.index(r, 0), MARK_ROLE) for r in range(view.model.rowCount())]
    assert marks.count("SAMPLE DATA") == 1 and not any("SAMPLE DATA" in c for c in cells)   # dashed "S" marker
    view.search.setText("democo")
    view.table.selectRow(0)
    assert view.detail.sample.isVisible()


def test_status_change_asks_reason_and_records_event(window, qtbot, seeded, monkeypatch, error_dialogs):
    from app.db.models import AlertStatusEvent

    factory, ids = seeded
    w = window()
    view = _alerts(w, qtbot)
    view.table.selectRow(0)
    assert view.detail.btn_investigate.isEnabled() and not view.detail.btn_escalate.isEnabled()
    monkeypatch.setattr(view, "ask_status", lambda alert, st: ("checked with exchange data today", None))
    view.detail.btn_investigate.click()
    qtbot.waitUntil(lambda: error_dialogs or (view.detail.alert and view.detail.alert["status"] == "investigating"))
    assert not error_dialogs, error_dialogs
    a = factory().get(Alert, ids["live"])
    assert a.status == "investigating" and "checked with exchange data" not in a.explanation
    ev = factory().query(AlertStatusEvent).filter_by(alert_id=ids["live"]).one()
    assert (ev.from_status, ev.to_status, ev.actor) == ("open", "investigating", "desktop analyst")
    qtbot.waitUntil(lambda: "open → investigating" in view.detail.history.toPlainText())


def test_close_needs_outcome_and_reopen(window, qtbot, seeded, monkeypatch):
    from app.db.models import AlertStatusEvent

    factory, ids = seeded
    w = window()
    view = _alerts(w, qtbot)
    view.table.selectRow(0)
    monkeypatch.setattr(view, "ask_status", lambda a, st: ("explained by a public results announcement",
                                                           "false_positive" if st == "closed" else None))
    view.detail.btn_close.click()
    qtbot.waitUntil(lambda: view.detail.alert and view.detail.alert["status"] == "closed")
    assert view.detail.btn_reopen.isEnabled() and not view.detail.btn_close.isEnabled()
    view.detail.btn_reopen.click()
    qtbot.waitUntil(lambda: view.detail.alert and view.detail.alert["status"] == "open")
    events = factory().query(AlertStatusEvent).filter_by(alert_id=ids["live"]).order_by(AlertStatusEvent.created_at).all()
    assert [(e.to_status, e.outcome) for e in events] == [("closed", "false_positive"), ("open", None)]


def test_generate_draft_sar_does_not_change_alert(window, qtbot, seeded, monkeypatch):
    factory, ids = seeded
    w = window()
    view = _alerts(w, qtbot)
    view.table.selectRow(0)
    before = factory().get(Alert, ids["live"])
    before_state = (before.status, before.escalated_to_sebi, before.explanation)

    shown = []
    monkeypatch.setattr(view, "show_sar", shown.append)
    view.detail.btn_sar.click()
    qtbot.waitUntil(lambda: bool(shown))
    assert "DRAFT" in shown[0]["text_document"]
    after = factory().get(Alert, ids["live"])
    assert (after.status, after.escalated_to_sebi, after.explanation) == before_state


def test_mark_escalated_only_from_investigating(window, qtbot, seeded, monkeypatch):
    factory, ids = seeded
    w = window()
    view = _alerts(w, qtbot)
    view.table.selectRow(0)
    assert not view.detail.btn_escalate.isEnabled()                       # open: not allowed

    monkeypatch.setattr(view, "ask_status", lambda alert, st: None)        # cancelled
    view.detail.btn_investigate.click()
    assert factory().get(Alert, ids["live"]).status == "open"

    monkeypatch.setattr(view, "ask_status", lambda alert, st: ("submitted via SCORES ref 123 today", None))
    view.detail.btn_investigate.click()
    qtbot.waitUntil(lambda: view.detail.alert and view.detail.alert["status"] == "investigating")
    view.detail.btn_escalate.click()
    qtbot.waitUntil(lambda: view.detail.alert and view.detail.alert["status"] == "escalated")
    a = factory().get(Alert, ids["live"])
    assert a.escalated_to_sebi is True and "ESCALATION NOTE" not in a.explanation


def test_status_dialog_validates_reason_and_outcome(qtbot):
    from desktop.dialogs.status_dialog import StatusDialog

    alert = {"instrument_symbol": "RELIANCE", "pattern_type": "volume_spike", "status": "open"}
    dlg = StatusDialog(alert, "closed")
    qtbot.addWidget(dlg)
    ok = dlg.buttons.button(dlg.buttons.StandardButton.Ok)
    dlg.reason_edit.setPlainText("too short")
    assert not ok.isEnabled()
    dlg.reason_edit.setPlainText("  a reason that is long enough  ")
    assert not ok.isEnabled()                                              # no outcome yet
    dlg.outcome_box.setCurrentIndex(dlg.outcome_box.findData("inconclusive"))
    assert ok.isEnabled() and dlg.outcome() == "inconclusive" and dlg.reason() == "a reason that is long enough"


def test_sar_export_txt_and_pdf_carry_draft_notice(tmp_path, seeded, qtbot):   # qtbot: QFont/QPdfWriter need a QApplication
    from app.alerts.sebi_report import DRAFT_NOTICE
    from app.services import alerts_service
    from desktop.dialogs.sar_dialog import pdf_document, save_sar_pdf, save_sar_txt

    factory, ids = seeded
    text = alerts_service.generate_sar_draft(factory(), ids["live"]).text_document
    assert all(line in text for line in DRAFT_NOTICE)
    assert "NOT A REGULATORY DETERMINATION" in text and "PFUTP MAPPING UNVERIFIED" in text

    save_sar_txt(text, str(tmp_path / "sar.txt"))
    save_sar_pdf(text, str(tmp_path / "sar.pdf"))
    assert (tmp_path / "sar.txt").read_text(encoding="utf-8") == text
    assert (tmp_path / "sar.pdf").read_bytes()[:4] == b"%PDF"
    assert pdf_document(text).toPlainText() == text            # PDF prints exactly the .txt text

    # Even a caller-supplied text without the notice gets it in both formats.
    bare = "some SAR text"
    save_sar_txt(bare, str(tmp_path / "bare.txt"))
    assert all(line in (tmp_path / "bare.txt").read_text(encoding="utf-8") for line in DRAFT_NOTICE)
    assert all(line in pdf_document(bare).toPlainText() for line in DRAFT_NOTICE)


def test_evidence_log_is_loaded_on_request_and_audited(window, qtbot, seeded):
    from app.security.access_log import EvidenceAccessLog

    factory, ids = seeded
    w = window()
    view = _alerts(w, qtbot)
    view.table.selectRow(0)
    assert factory().query(EvidenceAccessLog).count() == 0  # not pulled just by opening
    view.detail.btn_evidence.click()
    qtbot.waitUntil(lambda: bool(view.detail.evidence.toPlainText()))
    logs = factory().query(EvidenceAccessLog).all()
    assert [(l.alert_id, l.accessed_by) for l in logs] == [(ids["live"], "desktop")]


# ── Watchlist + Scan now ──────────────────────────────────────────────────────

def test_watchlist_instruments_and_filters(window, qtbot):
    w = window()
    w.go_to("watchlist")
    view = w.views["watchlist"]
    qtbot.waitUntil(lambda: view.inst_model.rowCount() == 2)
    view.asset_filter.setCurrentText("equity")
    assert view.inst_proxy.rowCount() == 1
    row = view.inst_proxy.source_row(0)
    assert row["symbol"] == "RELIANCE" and row["scanned"] == "yes"
    qtbot.waitUntil(lambda: view.quotes_model.rowCount() > 0)  # placeholders when not logged in
    assert view.quote_login.isVisible()


def test_scan_now_shows_results_in_home_and_watchlist(window, qtbot, monkeypatch):
    from app.services import scan_service

    calls = []

    def fake_scan(db, symbols=None, mode="manual", source="live_fyers"):
        calls.append((len(symbols), mode))
        return {"status": "complete", "scan_id": "s1", "timestamp": "2026-11-20T05:00:00Z",
                "symbols_scanned": len(symbols), "alerts_created": 1, "alerts_updated": 0,
                "detections": [{"symbol": "RELIANCE", "pattern": "volume_spike", "severity": "high",
                                "score": 0.7, "event_date": "2026-11-20", "new_alert": True,
                                "explanation_short": "12x volume"}]}

    monkeypatch.setattr(scan_service, "run_watchlist_scan", fake_scan)
    w = window()
    w.go_to("watchlist")
    view = w.views["watchlist"]
    view.scan_button.click()
    qtbot.waitUntil(lambda: view.results_model.rowCount() == 1)
    assert calls == [(mw.MainWindow.SCAN_LIMIT, "manual")]
    assert "1 new alerts" in view.scan_status.text()
    assert w.views["home"].results_model.rowCount() == 1
    home = w.views["home"]
    for b in (view.scan_button, home.scan_button):               # 60 s cooldown, so scans can't use up the rate limit
        assert not b.isEnabled() and b.text().startswith("Scan again in ")
    w.scan_now()                                                 # the command palette can't get around it
    assert len(calls) == 1
    w._scan_wait = 1
    w._scan_tick()
    assert view.scan_button.isEnabled() and home.scan_button.text() == "▶ Scan now"


def test_scan_now_reports_other_process(window, qtbot, monkeypatch):
    from app.services import scan_service

    monkeypatch.setattr(scan_service, "run_watchlist_scan", lambda *a, **k: {
        "status": "already_running", "message": "Scan already running in server:99:ab"})
    w = window()
    home = w.views["home"]
    home.scan_button.click()
    qtbot.waitUntil(lambda: "Scan already running in server:99:ab" in home.scan_status.text())


# ── Fyers login ───────────────────────────────────────────────────────────────

def test_fyers_login_opens_system_browser_and_exchanges_pasted_url(window, qtbot, monkeypatch):
    import desktop.dialogs.fyers_login as fl
    from app.services import live_service

    opened, exchanged = [], []
    monkeypatch.setattr(live_service, "generate_auth_url",
                        lambda: {"auth_url": "https://api-t1.fyers.in/api/v3/generate-authcode?x=1"})
    monkeypatch.setattr(live_service, "exchange_token",
                        lambda code: exchanged.append(code) or {"status": "ok", "message": "active"})
    monkeypatch.setattr(fl.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))

    w = window()
    dlg = fl.FyersLoginDialog(w)
    qtbot.addWidget(dlg)
    dlg.open_button.click()
    qtbot.waitUntil(lambda: bool(opened))
    assert opened[0].startswith("https://api-t1.fyers.in/")

    redirect = "https://trade.fyers.in/redirect?s=ok&auth_code=ABC.DEF&state=sentinel_auth"
    dlg.code.setText(redirect)
    dlg.activate_button.click()
    qtbot.waitUntil(lambda: bool(exchanged))
    assert exchanged == [redirect]          # parsing of auth_code happens in fyers_auth
    qtbot.waitUntil(lambda: dlg.result() == 1)  # QDialog.Accepted


def test_fyers_login_refuses_non_https(window, qtbot, monkeypatch):
    import desktop.dialogs.fyers_login as fl
    from app.services import live_service

    opened = []
    monkeypatch.setattr(live_service, "generate_auth_url", lambda: {"auth_url": "file:///C:/evil.exe"})
    monkeypatch.setattr(fl.QDesktopServices, "openUrl", lambda url: opened.append(url))
    dlg = fl.FyersLoginDialog(window())
    qtbot.addWidget(dlg)
    dlg.open_button.click()
    qtbot.waitUntil(lambda: "non-https" in dlg.message.text())
    assert opened == []


def test_fyers_login_error_is_shown_not_raised(window, qtbot, monkeypatch):
    import desktop.dialogs.fyers_login as fl
    from app.services import live_service
    from app.services.errors import Unauthorized

    def bad(code):
        raise Unauthorized("Token exchange failed: invalid auth code")

    monkeypatch.setattr(live_service, "exchange_token", bad)
    dlg = fl.FyersLoginDialog(window())
    qtbot.addWidget(dlg)
    dlg.code.setText("nonsense")
    dlg.activate_button.click()
    qtbot.waitUntil(lambda: "Activation failed" in dlg.message.text())
    assert dlg.activate_button.isEnabled()
