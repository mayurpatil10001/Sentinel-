"""Risk Forecast screen (NIRIKSHAK_JKL_SPEC L5)."""
from datetime import date

import pandas as pd
import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import QThreadPool  # noqa: E402
from PySide6.QtWidgets import QApplication, QGraphicsSimpleTextItem, QLabel  # noqa: E402

from app.nirikshak_ai.forecast import DISCLAIMER  # noqa: E402
from app.security.access_log import EvidenceAccessLog  # noqa: E402
from desktop.views.forecast import ForecastView, _Cell  # noqa: E402

RECORD = {"days": 4, "positives": 2, "precision_at_50": 0.02, "curve": []}
ROWS = [{"symbol": s, "sector": sec, "size": size, "risk_30d": r, "risk_90d": r, "weak_30d": None, "drivers": "low turnover"}
        for s, sec, size, r in (("AAA", "Textiles", "Small", 0.6), ("BBB", "Textiles", "Small", 0.4), ("CCC", "Power", "Large", 0.1))]


def test_screen_shows_the_label_counts_disclaimer_and_heatmap(qtbot):
    v = ForecastView(None)
    qtbot.addWidget(v)
    label = "Rule-based risk index — model not yet trained (2/30 resolved)"
    v._loaded({"day": "2026-12-03", "rows": ROWS, "label": label, "record": {30: RECORD, 90: {**RECORD, "days": 0, "precision_at_50": None}}})
    text = "\n".join(x.text() for x in v.findChildren(QLabel))
    assert DISCLAIMER == "Forecast of elevated risk based on public data. Not evidence of manipulation." and DISCLAIMER in text and label in text
    assert "30 days: 4 finished forecast days checked, 2 confirmed cases" in text and "90 days: 0 finished" in text
    cells = {i.key: i for i in v.scene.items() if isinstance(i, _Cell)}
    assert set(cells) == {("Textiles", "Small"), ("Power", "Large")} and "AAA 0.600: low turnover" in cells["Textiles", "Small"].toolTip()
    assert "0.500  (2)" in {i.text() for i in v.scene.items() if isinstance(i, QGraphicsSimpleTextItem)}
    v.pick(("Textiles", "Small"))
    assert v.model.rowCount() == 2
    v.everything.click()
    assert v.model.rowCount() == 3


@pytest.fixture
def window(qtbot, memory_db, error_dialogs, tmp_path, monkeypatch):
    from app.platform import profile
    from app.services import context_service
    import desktop.main_window as mw
    from desktop.settings import Settings
    platform = profile.build_platform("laptop", data_dir=str(tmp_path / "data"))
    monkeypatch.setattr(profile, "_shared", platform)
    monkeypatch.setattr(context_service, "industries", lambda p: {})
    n = len(STOCKS)
    platform.market_store.write("forecast", date(2026, 12, 3), pd.DataFrame({
        "symbol": STOCKS, "low_turnover": 0.9, "risk_30d": [1 - i / 100 for i in range(n)], "risk_90d": 0.5, "weak_30d": float("nan"),
        "trained_30d": False, "trained_90d": False, "drivers": "low turnover"}))
    w = mw.MainWindow(Settings(mode="live"), status_fn=lambda: {}, settings_path=tmp_path / "settings.json")
    qtbot.addWidget(w)
    w.show()
    yield w
    platform.job_runner.shutdown()


STOCKS = [f"ST{i:02d}" for i in range(12)]


def settle():
    for _ in range(4):
        QThreadPool.globalInstance().waitForDone(10_000)
        QApplication.processEvents()


def test_a_stock_joins_the_scan_only_after_its_own_confirmation_and_can_be_removed(window, memory_db, monkeypatch):
    from app.db.models import Instrument
    from app.services import scan_service as ss
    db, asked, answer = memory_db(), [], [False]
    assert ss.scan_list(db) == ss.SCAN_WATCHLIST and ss.scan_list(db, 15) == ss.SCAN_WATCHLIST[:15]
    window.go_to("forecast")
    settle()
    v = window.views["forecast"]
    monkeypatch.setattr(v, "confirm", lambda title, text: asked.append(text) or answer[0])
    assert not v.add.isEnabled()
    v.table.selectRow(0)
    v.add.click()
    settle()
    assert "ST00" in asked[0] and ss.forecast_stocks(db) == []                       # said no
    answer[0] = True
    v.add.click()
    settle()
    assert "added" in v.message.text() and ss.scan_list(db, 15) == ss.SCAN_WATCHLIST[:15] + [("ST00", "EQUITY")]
    assert db.query(Instrument).filter_by(symbol="ST00").count() == 1
    v.add.click()
    settle()
    assert "already" in v.message.text()
    for s in STOCKS[1:10]:
        ss.add_forecast_stock(db, s, "r")
    for s, why in (("ST10", "At most 10"), ("NOTHERE", "not in the latest")):
        with pytest.raises(ValueError, match=why):
            ss.add_forecast_stock(db, s, "r")

    window.go_to("watchlist")
    settle()
    wl = window.views["watchlist"]
    assert not wl.added_box.isHidden() and wl.added_model.rowCount() == 10 and wl.added_model.row(0)["source_text"] == "source: forecast"
    assert {r["symbol"]: r["scanned"] for r in wl.inst_model.rows}["ST00"] == "yes"
    wl.added.selectRow(0)
    gone = wl.added_proxy.source_row(0)["symbol"]
    wl.remove_added.click()
    settle()
    assert wl.added_model.rowCount() == 9 and len(ss.forecast_stocks(db)) == 9
    log = [r.alert_id for r in db.query(EvidenceAccessLog)]
    assert len(log) == 11 and "scan add:ST00" in log and f"scan remove:{gone}" in log and gone not in {w["symbol"] for w in ss.forecast_stocks(db)}


def test_generate_forecast_for_the_latest_stored_day_fills_the_screen(window, monkeypatch):
    from app.services import forecast_service
    calls = []
    monkeypatch.setattr(forecast_service, "generate_latest", lambda db: calls.append(db) or "Forecast for 04 Dec 2026: 12 stocks.")
    window.go_to("forecast")
    settle()
    v = window.views["forecast"]
    v.generate.click()
    settle()
    assert len(calls) == 1 and v.message.text() == "Forecast for 04 Dec 2026: 12 stocks." and v.generate.isEnabled()


def test_a_missing_reviewer_name_opens_settings_on_that_field(window, error_dialogs, monkeypatch):
    from PySide6.QtWidgets import QDialog, QLineEdit, QMessageBox, QPushButton
    from desktop.settings_dialog import SettingsDialog
    seen = []

    def press_settings(box):
        seen.append(box.text())
        next(b for b in box.findChildren(QPushButton) if b.text() == "Open Settings").click()
        return 0

    def type_name(dlg):
        dlg.show()
        QApplication.processEvents()
        seen.append(dlg.focusWidget() is dlg.reviewer)
        dlg.reviewer.setText("Asha")
        return QDialog.Accepted
    monkeypatch.setattr(QMessageBox, "exec", press_settings)
    monkeypatch.setattr(SettingsDialog, "exec", type_name)
    v = window.views["review"]
    v.selected, saved = "a1", []
    monkeypatch.setattr(v, "load", lambda fn, *a, **k: saved.append(a))
    v.write_verdict("inconclusive")
    assert seen == ["Set your reviewer name to record verdicts", True] and saved[0][:3] == ("a1", "inconclusive", "Asha")
    window.settings.reviewer_name = ""
    monkeypatch.setattr(v, "ask_open_settings", lambda: False)                       # cancelled: nothing saved, notes kept
    v.notes.setText("my note")
    v.write_verdict("inconclusive")
    assert len(saved) == 1 and v.notes.text() == "my note"


def test_briefing_has_the_forecast_disclaimer():
    from pathlib import Path
    import desktop.views.briefing as b
    assert "Banner(FORECAST_DISCLAIMER" in Path(b.__file__).read_text(encoding="utf-8")
