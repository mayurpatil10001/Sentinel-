"""Presentation mode: no person or company name on any screen or in any export; stock symbols stay."""
import csv
import uuid
from datetime import date, datetime

import pandas as pd
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")

from PySide6.QtCore import QEvent, Qt, QThreadPool  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractButton, QApplication, QComboBox, QGraphicsSimpleTextItem, QGraphicsView, QLabel, QLineEdit, QPlainTextEdit, QTableView,
)

import desktop.main_window as mw  # noqa: E402
from app.db.models import Alert, Fingerprint, Instrument, SebiOrder, InstrumentType, Verdict  # noqa: E402
from app.nirikshak_ai.network import DISCLAIMER  # noqa: E402
from app.security.access_log import EvidenceAccessLog  # noqa: E402
from app.services import network_service, presentation_service  # noqa: E402
from desktop.settings import Settings  # noqa: E402
from desktop.views import VIEWS  # noqa: E402

PEOPLE = ["Harshita Examplewala", "Quillfeather Securities Pvt Ltd", "Zebronix Widgets Limited"]
HIDDEN = ("harshita", "examplewala", "quillfeather", "zebronix")
DAY = date(2026, 11, 27)


@pytest.fixture
def window(qtbot, memory_db, error_dialogs, tmp_path, monkeypatch):
    from app.platform import profile
    platform = profile.build_platform("laptop", data_dir=str(tmp_path / "data"))
    monkeypatch.setattr(profile, "_shared", platform)
    presentation_service.forget()
    db = memory_db()
    inst = Instrument(id=str(uuid.uuid4()), symbol="RELIANCE", exchange="NSE", instrument_type=InstrumentType.EQUITY, source="eod_daily")
    db.add(inst)
    db.flush()
    start = datetime(2026, 11, 27, 4)
    alert = Alert(instrument_id=inst.id, pattern_type="bulk_deal_roundtrip", severity="high", score=0.7, accounts_involved=[PEOPLE[1]],
                  window_start=start, window_end=start, event_date=DAY, status="open", escalated_to_sebi=False, source="eod_daily",
                  explanation=f"{PEOPLE[1]} bought and sold; {PEOPLE[2]} is the company.", detected_at=start)
    db.add(alert)
    db.flush()
    db.add(Verdict(alert_id=alert.id, label="inconclusive", source="analyst", reviewer=PEOPLE[0], weight=1.0, notes=f"asked {PEOPLE[1]}"))
    db.add(EvidenceAccessLog(alert_id=alert.id, accessed_by=PEOPLE[0], used_raw_ids=False, evidence_row_count=0))
    network_service.add_names(db, [(n, "bulk_deals", DAY) for n in PEOPLE])
    network_service.add_order(platform, db, "WTM/1", DAY, PEOPLE[:2], ["RELIANCE"], "https://www.sebi.gov.in/x")
    db.add(SebiOrder(url="https://www.sebi.gov.in/order-in-respect-of-ms-harshita-examplewala-in-the-matter-of-zebronix-widgets-limited.html", order_date=DAY,
                     title="Order in respect of Harshita Examplewala in the matter of Zebronix Widgets Limited", status="proposed",
                     fields={"order_ref": "WTM/1", "company": PEOPLE[2], "kind": "pump and dump", "noticees": PEOPLE[:2], "symbol": "RELIANCE"}))
    db.add(Fingerprint(ref="sebi:1", label="SEBI order WTM/1", symbol="OLDCASE", kind="pump and dump", start=DAY, end=DAY, known_on=DAY, status="confirmed",
                       url="https://www.sebi.gov.in/harshita-examplewala.html", data={"seq": [[float(i)] * 8 for i in range(20)]}))
    db.commit()
    match = dict.fromkeys(("shape", "profile", "rotation", "entities"), 0.5)
    platform.market_store.write("fingerprint_matches", DAY, pd.DataFrame([{"symbol": "RELIANCE", "rank": 1, "similarity": 0.8, "case_ref": "sebi:1",
        "case_label": "SEBI order WTM/1", "days": 10, "case_days": 12, "strongest": "shape", "reason": "Trajectory resembles SEBI order WTM/1.", **match}]))
    platform.market_store.write("residuals", DAY, pd.DataFrame([{"symbol": "RELIANCE", "log_return_pz": 1.0}]))
    platform.market_store.write("cm_bhavcopy", DAY, pd.DataFrame([{"symbol": "RELIANCE", "close": 1.0, "high": 1.0, "low": 1.0, "turnover": 1.0, "volume": 1.0}]))
    db.close()
    w = mw.MainWindow(Settings(mode="live", reviewer_name=PEOPLE[0]), status_fn=lambda: {})
    qtbot.addWidget(w)
    w.show()
    yield w
    presentation_service.active = False
    presentation_service.forget()
    platform.job_runner.shutdown()


def settle():
    for _ in range(4):
        QThreadPool.globalInstance().waitForDone(10_000)
        QApplication.processEvents()
        QApplication.sendPostedEvents(None, QEvent.DeferredDelete)      # screens replaced by Presentation mode


def visible_text(w) -> str:
    out = [x.text() for kind in (QLabel, QAbstractButton, QLineEdit) for x in w.findChildren(kind)]
    out += [x.toolTip() for x in w.findChildren(QLabel)] + [x.toPlainText() for x in w.findChildren(QPlainTextEdit)]
    out += [x.itemText(i) for x in w.findChildren(QComboBox) for i in range(x.count())]
    for t in w.findChildren(QTableView):
        m = t.model()
        out += [str(m.data(m.index(r, c), role) or "") for r in range(m.rowCount()) for c in range(m.columnCount())
                for role in (Qt.DisplayRole, Qt.ToolTipRole)]
    out += [i.text() for v in w.findChildren(QGraphicsView) if v.scene() for i in v.scene().items()
            if isinstance(i, QGraphicsSimpleTextItem)]
    return "\n".join(out)


def all_screens(w) -> dict:
    text = {}
    for key, _title, _ in VIEWS:
        w.go_to(key)
        settle()
        view = w.views[key]
        table = next((t for _l, t in getattr(view, "tables", []) if t.model().rowCount()), None)
        if table is not None and key in ("alerts", "review"):
            table.selectRow(0)
            settle()
        if key == "sebi":
            view.review.table.selectRow(0)
            settle()
        if key == "fingerprints":
            view.table.selectRow(0)
            settle()
        if key == "network":
            view.find.setText("RELIANCE")
            view.search()
            settle()
        text[key] = visible_text(w)
    return text


def test_no_name_on_any_screen(window):
    named = all_screens(window)
    assert "resembles SEBI order WTM/1" in named["alerts"] and not window.views["alerts"].detail.resembles.frame.isHidden()
    for key in ("network", "audit", "alerts", "sebi", "fingerprints"):                     # names are there without Presentation mode
        assert any(h in named[key].lower() for h in HIDDEN), key
    window.status.presentation_button.setChecked(True)
    settle()
    masked = all_screens(window)
    for key, text in masked.items():
        assert [line for line in text.splitlines() if any(h in line.lower() for h in HIDDEN)] == [], key
    assert "ENT-" in masked["network"] and "RELIANCE" in masked["alerts"]


def test_network_screen_has_the_disclaimer(window):
    assert DISCLAIMER in visible_text(window.views["network"])


def test_exports_have_tokens_unless_real_names_are_chosen_and_that_is_recorded(window, tmp_path, memory_db, monkeypatch):
    window.go_to("audit")
    settle()
    out = tmp_path / "a.csv"
    read = lambda: " ".join(" ".join(r) for r in csv.reader(open(out, encoding="utf-8-sig"))).lower()
    reveals = lambda: memory_db().query(EvidenceAccessLog).filter(EvidenceAccessLog.alert_id.like("names:%")).count()
    monkeypatch.setattr(window, "choose_table", lambda tables: tables[0])
    monkeypatch.setattr(window, "choose_export_path", lambda _n: str(out))
    window.export_current()
    settle()
    assert "ent-" in read() and "harshita" not in read() and reveals() == 0
    window.export_current(True)
    settle()
    assert "harshita" in read() and reveals() == 1
