"""
tests/test_desktop_phase2b.py
=============================
Phase 2b desktop views: Instruments, Detectors, Backtest, Sources, Audit,
System, and CSV export of every table (File → Export). Skipped without
PySide6 / pytest-qt.
"""
import csv
import uuid
from datetime import datetime, timedelta

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtWidgets import QLabel  # noqa: E402

from PySide6.QtCore import QThreadPool  # noqa: E402

import desktop.main_window as mw  # noqa: E402
from app.db.models import Alert, Instrument, InstrumentType, ScanRun  # noqa: E402
from app.security.access_log import EvidenceAccessLog  # noqa: E402
from desktop.settings import Settings  # noqa: E402
from desktop.views import VIEWS  # noqa: E402

NOW = datetime(2026, 11, 20, 5, 0)


@pytest.fixture
def seeded(memory_db):
    db = memory_db()
    rel = Instrument(id=str(uuid.uuid4()), symbol="RELIANCE", exchange="NSE", instrument_type=InstrumentType.EQUITY,
                     source="live_fyers", avg_daily_volume_30d=5_000_000, avg_order_size_30d=500,
                     avg_daily_turnover_30d=1.2e10)
    demo = Instrument(id=str(uuid.uuid4()), symbol="DEMOCO", exchange="NSE",
                      instrument_type=InstrumentType.PENNY_STOCK, source="synthetic_demo")
    db.add_all([rel, demo])
    db.flush()
    live = Alert(instrument_id=rel.id, pattern_type="volume_spike", severity="high", score=0.72,
                 accounts_involved=[], window_start=NOW, window_end=NOW + timedelta(hours=6),
                 event_date=NOW.date(), explanation="=HYPERLINK(\"http://x\") 12x volume", status="open",
                 escalated_to_sebi=False, source="live_fyers", detected_at=NOW)
    fake = Alert(instrument_id=demo.id, pattern_type="coordinated_pump", severity="critical", score=0.91,
                 accounts_involved=["A1"], window_start=NOW, window_end=NOW + timedelta(hours=6),
                 event_date=NOW.date(), explanation="synthetic pump", status="open",
                 escalated_to_sebi=False, source="synthetic_demo", detected_at=NOW)
    db.add_all([live, fake])
    db.flush()
    db.add_all([
        EvidenceAccessLog(alert_id=live.id, accessed_by="desktop", used_raw_ids=False, evidence_row_count=0),
        EvidenceAccessLog(alert_id=fake.id, accessed_by="system", used_raw_ids=True, evidence_row_count=4),
        ScanRun(started_at=NOW, finished_at=NOW, mode="manual", status="ok", symbols_scanned=10,
                symbols_failed=0, detections=2, alerts_created=1, alerts_updated=1),
    ])
    db.commit()
    ids = {"rel": rel.id, "live": live.id, "demo": fake.id}
    db.close()
    return memory_db, ids


def _status(mode="live"):
    return {"mode": mode, "db_path": ":memory:",
            "scheduler": {"running": False, "state": "stopped", "other_process": False, "message": "Scheduler stopped"},
            "last_scan": {}, "fyers": {"token_valid": False, "token_date": None, "error": None}}


@pytest.fixture
def window(qtbot, seeded, error_dialogs):
    def _make(mode="live", **kw):
        w = mw.MainWindow(Settings(mode=mode), status_fn=lambda: _status(mode), **kw)
        qtbot.addWidget(w)
        w.show()
        return w
    return _make


def _go(w, qtbot, key, ready):
    w.go_to(key)
    view = w.views[key]
    qtbot.waitUntil(lambda: ready(view), timeout=8000)
    return view


# ── views ─────────────────────────────────────────────────────────────────────

def test_instruments_table_and_detail(window, qtbot, seeded):
    _, ids = seeded
    w = window()
    v = _go(w, qtbot, "instruments", lambda v: v.model.rowCount() == 2)
    v.search.setText("reli")
    assert v.proxy.rowCount() == 1
    v.table.selectRow(0)
    qtbot.waitUntil(lambda: v.alerts_model.rowCount() == 1)
    body = v.detail_body.text()
    assert "Avg order size (30D): 500 shares" in body       # a quantity, not rupees
    assert "₹12,000,000,000" in body
    assert v.alerts_model.row(0)["id"] == ids["live"]


def test_detectors_live_vs_synthetic_and_registry(window, qtbot):
    w = window()
    v = _go(w, qtbot, "detectors", lambda v: v.model.rowCount() == 11 and v.registry_model.rowCount() > 0)
    by_id = {r["id"]: r for r in v.model.rows}
    for d in ("spoofing", "circular_trading", "coordinated_pump"):
        assert by_id[d]["availability"] == "synthetic only"
    assert by_id["oi_manipulation"]["availability"] == "live (Fyers)"
    assert all(r["validated"] == "no" for r in v.model.rows)
    assert {r["basis"] for r in v.registry_model.rows} == {"UNVALIDATED_HEURISTIC"}
    v.table.selectRow(0)
    assert "Thresholds" in v.detail.toPlainText()


def test_detectors_run_spoofing_asks_first(window, qtbot, monkeypatch):
    from app.services import alerts_service

    calls = []
    monkeypatch.setattr(alerts_service, "run_spoofing", lambda db, iid, wm: calls.append((iid, wm)) or [])
    w = window()
    v = _go(w, qtbot, "detectors", lambda v: v.instrument.count() == 2)
    monkeypatch.setattr(v, "confirm_run", lambda label: False)
    v.run_spoof.click()
    assert calls == []
    monkeypatch.setattr(v, "confirm_run", lambda label: True)
    v.run_spoof.click()
    qtbot.waitUntil(lambda: "No spoofing pattern" in v.run_result.text())
    assert len(calls) == 1


def test_backtest_shows_untestable_prominently(window, qtbot):
    w = window()
    v = _go(w, qtbot, "backtest", lambda v: v.cases_model.rowCount() >= 1)
    assert "untestable" in v.honest.text().lower()
    assert v.t_untestable.value.text() == str(sum(1 for c in v.cases_model.rows if c.get("run_verdict") == "UNTESTABLE"))
    v.cases.selectRow(0)
    assert "Conclusion:" in v.case_detail.toPlainText()
    assert v.section.count() > 0


def test_sources_and_audit(window, qtbot, seeded):
    _, ids = seeded
    w = window()
    s = _go(w, qtbot, "sources", lambda v: v.model.rowCount() > 0)
    assert any(r["source"] == "Fyers API v3" for r in s.model.rows)
    assert {r["health"] for r in s.model.rows} <= {"ok", "degraded", "not integrated"}
    from app.ingest.sources import SOURCES, UNAVAILABLE
    qtbot.waitUntil(lambda: s.public_model.rowCount() == len(SOURCES) + len(UNAVAILABLE))
    assert {r["gate"] for r in s.public_model.rows} == {"no data yet", "not used"}   # empty temp store, honest
    assert ("Public NSE files", s.public_table) in s.tables                # exportable to CSV

    a = _go(w, qtbot, "audit", lambda v: v.model.rowCount() == 2)
    assert {r["ids"] for r in a.model.rows} == {"raw", "hashed"}
    a.alert_filter.setText(ids["live"])
    a.refresh()
    qtbot.waitUntil(lambda: a.model.rowCount() == 1)
    assert a.model.row(0)["accessed_by"] == "desktop"


def test_system_view_real_numbers_and_scheduler_controls(window, qtbot):
    started, stopped = [], []
    w = window(start_fn=started.append, stop_fn=lambda: stopped.append(True))
    v = _go(w, qtbot, "system", lambda v: v.counts_model.rowCount() > 0)
    counts = {r["table"]: r["rows"] for r in v.counts_model.rows}
    assert counts["alerts"] == 2 and counts["scan_runs"] == 1
    assert v.runs_model.rowCount() == 1
    assert v.t_sched.value.text() == "stopped"
    v.start_btn.click()
    qtbot.waitUntil(lambda: started == [5])


# ── CSV export ────────────────────────────────────────────────────────────────

def test_export_enabled_on_every_screen(window):
    w = window()
    for i, (key, _, _) in enumerate(VIEWS):
        w.nav.setCurrentRow(i)
        assert w.export_action.isEnabled(), key


def test_export_alerts_csv_as_shown_with_sample_column_and_formula_guard(window, qtbot, monkeypatch, tmp_path):
    w = window("demo")
    v = _go(w, qtbot, "alerts", lambda v: v.model.rowCount() == 2)
    out = tmp_path / "alerts.csv"
    monkeypatch.setattr(w, "choose_export_path", lambda name: str(out))
    w.export_current()
    QThreadPool.globalInstance().waitForDone(10_000)
    rows = list(csv.reader(out.open(encoding="utf-8-sig")))
    assert rows[0][0] == "Scrip" and rows[0][-1] == "Sample data"
    data = {r[0]: r for r in rows[1:]}
    assert data["DEMOCO"][-1] == "yes" and data["RELIANCE"][-1] == "no"
    explanation_col = rows[0].index("Assessment")  # visible columns only
    assert data["RELIANCE"][explanation_col].startswith("Statistical outlier")

    v.severity.setCurrentText("critical")       # export follows the filter
    w.export_current()
    QThreadPool.globalInstance().waitForDone(10_000)
    rows = list(csv.reader(out.open(encoding="utf-8-sig")))
    assert [r[0] for r in rows[1:]] == ["DEMOCO"]


def test_export_guards_formulas(qtbot, memory_db):
    from desktop.export import _cell

    assert _cell('=HYPERLINK("http://x")') == '\'=HYPERLINK("http://x")'
    assert _cell("+1") == "'+1" and _cell("@SUM(A1)") == "'@SUM(A1)"
    assert _cell(-3.5) == -3.5 and _cell("ok") == "ok" and _cell(None) == ""


def test_export_picks_table_on_multi_table_screens(window, qtbot, monkeypatch, tmp_path):
    w = window()
    v = _go(w, qtbot, "system", lambda v: v.counts_model.rowCount() > 0)
    out = tmp_path / "runs.csv"
    monkeypatch.setattr(w, "choose_table", lambda tables: next(t for t in tables if t[0] == "Scan runs"))
    monkeypatch.setattr(w, "choose_export_path", lambda name: str(out))
    w.export_current()
    QThreadPool.globalInstance().waitForDone(10_000)
    rows = list(csv.reader(out.open(encoding="utf-8-sig")))
    assert rows[0][:3] == ["Started (UTC)", "Mode", "Status"] and len(rows) == 2


# ── honesty: no fabricated claims anywhere on the 2b screens ─────────────────

FORBIDDEN = ("SHA-256", "Zero False", "100% Honest", "0% Thread", "Zero Leakage", "6 of 6",
             "ML Confidence", "Indian Evidence Act", "ryptographic", "273 / 273", "Officer SO-")


def test_no_fabricated_claims_on_any_screen(window, qtbot):
    w = window()
    for key in ("instruments", "detectors", "backtest", "sources", "audit", "system", "home", "alerts", "watchlist"):
        w.go_to(key)
    qtbot.wait(1500)
    text = " ".join(lbl.text() for lbl in w.findChildren(QLabel))
    for bad in FORBIDDEN:
        assert bad not in text, bad
    refs = w.views["backtest"].findChildren(QLabel)
    assert not any("PFUTP" in l.text() or "Reg. 4" in l.text() for l in refs)
