"""SEBI Order Review (part of SEBI Import): confirm or correct what was read from an order before anything uses it."""
from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from app.ingest.sebi_extract import KINDS
from desktop.views.fingerprints import _platform, told
from desktop.widgets.common import make_table

COLUMNS = [("order_date", "Date", "text"), ("status_text", "Status", "text"), ("kind", "Kind", "text"), ("title", "Order", "text")]
STATUS = {"new": "not read yet", "proposed": "to review", "needs_manual": "fill in by hand", "confirmed": "confirmed", "rejected": "not used"}
TEXTS = [("order_ref", "Order number"), ("company", "Company"), ("symbol", "NSE symbol (empty if not on NSE)"), ("period_start", "Period from (YYYY-MM-DD)"),
         ("period_end", "Period to (YYYY-MM-DD)")]
CHOICES = [("order_type", "Order type", {"": "choose…", "interim": "interim", "final": "final"}),
           ("outcome", "Outcome", {"": "choose…", "confirmed": "violation found", "dismissed": "dismissed"}),
           ("kind", "Kind", {"": "other", **{k: k for k in KINDS}})]


def _so():
    from app.services import sebi_order_service
    return sebi_order_service


class OrderReview(QWidget):
    """`view` is the SEBI Import screen; it runs the workers and asks for confirmation."""

    def __init__(self, view):
        super().__init__(view)
        self.view, self.order = view, None
        self.table, self.model, self.proxy = make_table(COLUMNS, empty_text="No orders yet. Press Check for new orders.")
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.select())
        self.table.setMinimumHeight(380)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.check, self.yearly, self.link = QPushButton("Check for new orders"), QPushButton("Add 2020–2022 summaries"), QPushButton("Add by link…")
        self.check.clicked.connect(lambda: self._job(self._refresh_text, "Reading SEBI's list and up to 10 orders…"))
        self.yearly.clicked.connect(lambda: self._job(lambda db: f"{_so().add_yearly(db)['added']} older orders added.", "Reading SEBI's yearly summaries…"))
        self.link.clicked.connect(self.add_link)
        self.open = QPushButton("Open order")
        self.open.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self.order["url"])))
        self.reject, self.accept = QPushButton("Don't use"), QPushButton("Confirm…")
        self.accept.setObjectName("primary")
        self.reject.clicked.connect(lambda: self.decide(False))
        self.accept.clicked.connect(self.preview)
        self.inputs = {k: QLineEdit() for k, _l in TEXTS}
        for k, _label, options in CHOICES:
            self.inputs[k] = QComboBox()
            for value, text in options.items():
                self.inputs[k].addItem(text, value)
        self.noticees = QPlainTextEdit()
        self.noticees.setMinimumHeight(110)
        form = QFormLayout()
        for k, label in [*TEXTS, *((k, label) for k, label, _o in CHOICES)]:
            form.addRow(label, self.inputs[k])
        form.addRow("Noticees, one per line", self.noticees)
        buttons = QHBoxLayout()
        for b in (self.open, self.reject, self.accept):
            buttons.addWidget(b)
        right = QFrame()
        right.setObjectName("card")
        rl = QVBoxLayout(right)
        rl.addLayout(form)
        rl.addLayout(buttons)
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(right)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 4)
        bar = QHBoxLayout()
        bar.addWidget(self.message, 1)
        for b in (self.check, self.yearly, self.link):
            bar.addWidget(b)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(bar)
        lay.addWidget(split, 1)
        self.select()

    @staticmethod
    def _refresh_text(db) -> str:
        r = _so().refresh(db)
        return f"{r['added']} new orders, {r['read']} read, {r['waiting']} still to read."

    def refresh(self) -> None:
        self.view.load(_so().orders, on_result=lambda rows: self.model.set_rows([{**r, "status_text": STATUS[r["status"]]} for r in rows]))

    def _job(self, fn, text: str) -> None:
        self.message.setText(text)
        bar = (self.check, self.yearly, self.link)
        for b in bar:
            b.setEnabled(False)

        def done(message: str) -> None:
            self.message.setText(message)
            for b in bar:
                b.setEnabled(True)
            self.refresh()
        self.view.run(told(fn), done)

    def add_link(self) -> None:
        url, ok = QInputDialog.getText(self, "Add a SEBI order", "Link to the order's page on www.sebi.gov.in:")
        if ok and url.strip():
            self._job(lambda db: _so().add_link(db, url) and "Order added.", "Reading the order…")

    def select(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self.order = self.proxy.source_row(rows[0].row()) if rows else None
        f = (self.order or {}).get("fields", {})
        for k, w in self.inputs.items():
            if isinstance(w, QComboBox):
                w.setCurrentIndex(max(0, w.findData(f.get(k) or "")))
            else:
                w.setText(f.get(k) or "")
        self.noticees.setPlainText("\n".join(f.get("noticees", [])))
        undecided = self.order is not None and self.order["status"] not in ("confirmed", "rejected")
        for w in (self.accept, self.reject):
            w.setEnabled(undecided)
        self.open.setEnabled(self.order is not None and "ENT-" not in self.order["url"])          # a hidden name breaks the link

    def fields(self) -> dict:
        out = {k: w.currentData() if isinstance(w, QComboBox) else w.text() for k, w in self.inputs.items()}
        return {**out, "noticees": self.noticees.toPlainText().splitlines()}

    def preview(self) -> None:
        oid, fields = self.order["id"], self.fields()

        def ask(r) -> None:
            if isinstance(r, str):
                self.message.setText(r)
            elif self.view.confirm("Confirm SEBI order", f"{len(r['matched'])} matching alert(s) get a permanent SEBI verdict. The order also goes into the "
                                                         "network and the fingerprint library. Confirm?"):
                self.decide(True, oid, fields)
        self.view.run(told(lambda db: _so().preview(db, oid, fields)), ask)

    def decide(self, confirmed: bool, oid=None, fields=None) -> None:
        if not self.view.has_reviewer():
            return
        oid, who = oid or self.order["id"], self.view.reviewer

        def job(db) -> str:
            n = _so().decide(_platform(), db, oid, confirmed, fields or {}, who)["verdicts"]
            return f"Confirmed. {n} SEBI verdict(s) written." if confirmed else "Marked as not used."
        self._job(job, "Saving…")
