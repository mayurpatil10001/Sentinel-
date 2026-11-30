"""
Detectors: every detector, its data source, live vs synthetic-only, its
thresholds and their UNVALIDATED_HEURISTIC status, plus the threshold registry.

The HTML "⚡ Test Detector Live" button ran the spoofing detector on the first
instrument's STORED orders and wrote alerts while calling it a "simulation".
Here it is labelled for what it does and asks first.
"""
import json

from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QSplitter,
    QVBoxLayout, QWidget,
)

from app.services import alerts_service, instruments_service, system_service
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, make_table

AVAILABILITY = {
    "ACTIVE": "live (Fyers)",
    "ACTIVE_CONDITIONAL": "live (near expiry only)",
    "NOT_ACTIVE": "synthetic only",
    "EOD": "end of day (public NSE files)",
}
COLUMNS = [
    ("name", "Detector", "text"),
    ("availability", "Data", "text"),
    ("description", "What it looks for", "text"),
    ("validated", "Validated on real manipulation", "text"),
    ("neg_control", "Negative-control tested", "text"),
    ("threshold_labels", "Threshold status", "text"),
]
REGISTRY_COLUMNS = [
    ("name", "Threshold", "text"),
    ("value", "Value", "text"),
    ("basis", "Basis", "text"),
    ("validated", "Validated", "text"),
    ("citation", "Citation", "text"),
    ("notes", "Notes", "text"),
]
HONESTY = (
    "Every threshold is labelled UNVALIDATED_HEURISTIC. No SEBI order number, date or URL has been "
    "verified as the source for any numeric threshold. NIRIKSHAK cannot detect order-book spoofing, "
    "layering, circular trading or coordinated manipulation on real data without order/account-level "
    "data for all market participants (not available via broker APIs). An alert is a statistical "
    "outlier — not a finding of manipulation. No false-positive rate has been measured against "
    "confirmed cases."
)


def detector_rows(status: dict) -> list:
    return [{
        **d,
        "name": d["id"].replace("_", " "),
        "availability": AVAILABILITY.get(d["data_availability"], d["data_availability"]),
        "validated": "yes" if d.get("validated_against_real_manipulation") else "no",
        "neg_control": "yes" if d.get("negative_control_tested") else "no",
    } for d in status["detectors"]]


def registry_rows(status: dict) -> list:
    return [
        {"name": name, "value": str(e.get("value")), "basis": e.get("basis"),
         "validated": "yes" if e.get("validated") else "no", "citation": e.get("citation"),
         "notes": e.get("notes")}
        for name, e in (status.get("threshold_registry") or {}).get("thresholds", {}).items()
    ]


class DetectorsView(BaseView):
    key = "detectors"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("Detectors")
        title.setObjectName("viewTitle")
        self.summary = QLabel("")
        self.summary.setWordWrap(True)

        self.table, self.model, _ = make_table(COLUMNS)
        self.table.selectionModel().selectionChanged.connect(self._selected)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)

        self.instrument = QComboBox()
        self.instrument.setMinimumWidth(180)
        self.run_spoof = QPushButton("Run spoofing detector on stored orders…")
        self.run_spoof.setToolTip("Uses order data already in the database (synthetic in this build). "
                                  "Any signal is saved as an alert.")
        self.run_spoof.clicked.connect(self.run_spoofing)
        self.run_result = QLabel("")
        run_bar = QHBoxLayout()
        run_bar.addWidget(QLabel("Instrument:"))
        run_bar.addWidget(self.instrument)
        run_bar.addWidget(self.run_spoof)
        run_bar.addWidget(self.run_result, 1)

        right = QWidget()
        r = QVBoxLayout(right)
        r.addWidget(QLabel("Thresholds, data notes and backtest verdict"))
        r.addWidget(self.detail, 1)
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        self.registry, self.registry_model, _ = make_table(REGISTRY_COLUMNS)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(Banner(HONESTY, kind="warn"))
        layout.addWidget(self.summary)
        layout.addWidget(split, 2)
        layout.addLayout(run_bar)
        layout.addWidget(QLabel("Threshold registry"))
        layout.addWidget(self.registry, 2)
        self.tables = [("Detectors", self.table), ("Threshold registry", self.registry)]

    def refresh(self) -> None:
        self.run(system_service.detector_status, self._loaded)
        self.load(instruments_service.list_instruments, on_result=self._instruments)

    def _loaded(self, status: dict) -> None:
        self.summary.setText(status.get("honest_summary", ""))
        self.model.set_rows(detector_rows(status))
        self.registry_model.set_rows(registry_rows(status))
        if not self.table.selectionModel().selectedRows():
            self.table.selectRow(0)

    def _instruments(self, items) -> None:
        current = self.instrument.currentData()
        self.instrument.clear()
        for i in items:
            self.instrument.addItem(f"{i.symbol} ({i.exchange})", i.id)
        if current:
            idx = self.instrument.findData(current)
            if idx >= 0:
                self.instrument.setCurrentIndex(idx)

    def _selected(self, *_) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        d = self.model.row(self.table.model().mapToSource(rows[0]).row())
        self.detail.setPlainText(
            f"{d['name'].upper()}  —  {d['availability']}\n{d.get('file', '')}\n\n"
            f"Thresholds ({d.get('threshold_labels')}):\n"
            + "\n".join(f"  {k}: {v}" for k, v in (d.get("thresholds") or {}).items())
            + f"\n\nData: {d.get('data_note', '')}\n\n"
            f"Negative control: {d.get('negative_control_note', '')}\n\n"
            f"Backtest: {d.get('backtest_verdict', '')}"
        )

    def confirm_run(self, label: str) -> bool:
        return QMessageBox.question(
            self, "Run spoofing detector",
            f"Run the spoofing detector over the orders stored for {label}?\n\n"
            "This uses order data already in the database (synthetic in this build, since no "
            "broker provides market-wide order data). Any signal found is saved as an alert.",
        ) == QMessageBox.Yes

    def run_spoofing(self) -> None:
        instrument_id = self.instrument.currentData()
        if not instrument_id or not self.confirm_run(self.instrument.currentText()):
            return
        self.load(alerts_service.run_spoofing, instrument_id, 30, on_result=self._spoof_done)

    def _spoof_done(self, alerts: list) -> None:
        self.run_result.setText(
            f"{len(alerts)} spoofing alert(s) from stored orders" if alerts
            else "No spoofing pattern in the stored orders for this instrument."
        )
