"""
Alerts: filterable/sortable queue + detail panel (explanation, evidence log,
raw record), status changes and the draft SAR.

Honesty rules (ported from the HTML dashboard):
  - "Rule Score" only; the ML column shows "—" (there is no ML model).
  - No PFUTP clause text in rows or the detail panel — only in the SAR export.
  - synthetic_demo rows are labelled SAMPLE DATA.
"""
import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from app.services import alerts_service
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, make_table

ASSESSMENT = "Statistical outlier — not a finding of manipulation"

COLUMNS = [
    ("instrument_symbol", "Scrip", "text"),
    ("pattern_label", "Pattern", "text"),
    ("severity", "Severity", "severity"),
    ("score", "Rule Score", "float3"),
    ("ml_anomaly_score", "ML score", "float3"),
    ("status", "Status", "text"),
    ("event_date", "Event date", "text"),
    ("accounts_n", "Accounts", "int"),
    ("source", "Source", "text"),
    ("exchange", "Exchange", "text"),
    ("assessment", "Assessment", "text"),
]
EVENT_DATE_COLUMN = [c[0] for c in COLUMNS].index("event_date")
SEVERITIES = ["critical", "high", "medium", "low"]
STATUSES = ["open", "investigating", "escalated", "closed"]


def _prepare(item: dict) -> dict:
    row = dict(item)
    row["pattern_label"] = item["pattern_type"].replace("_", " ")
    if (item.get("occurrences") or 1) > 1:
        row["pattern_label"] += f"  ({item['occurrences']}×)"
    row["assessment"] = ASSESSMENT
    row["accounts_n"] = len(item.get("accounts_involved") or [])
    return row


def _sample_badge(row: dict, key: str):
    return "SAMPLE DATA" if key == "instrument_symbol" and row.get("is_sample_data") else None


class AlertDetail(QWidget):
    def __init__(self, view, parent=None):
        super().__init__(parent)
        self.view = view
        self.alert = None

        self.title = QLabel("Select an alert")
        self.title.setObjectName("detailTitle")
        self.sample = Banner("SAMPLE DATA — synthetic demo row, not a real detection.", kind="sample")
        self.sample.hide()
        self.meta = QLabel("")
        self.meta.setWordWrap(True)
        self.scores = QLabel("")
        self.scores.setObjectName("scores")
        self.scores.setTextFormat(Qt.PlainText)
        note = Banner(
            "This alert is a statistical outlier flag. It is not a finding of manipulation. "
            "SEBI PFUTP regulation references appear only in the draft SAR export, labelled "
            "informational and unverified.", kind="info",
        )
        self.explanation = QPlainTextEdit()
        self.explanation.setReadOnly(True)

        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Notes for the status change (optional, stored on the alert)")
        self.btn_investigate = QPushButton("Mark under investigation")
        self.btn_close_fp = QPushButton("Close (false positive)")
        self.btn_sar = QPushButton("Generate draft SAR")
        self.btn_sar.setToolTip("View, copy or save a draft. Does not change the alert.")
        self.btn_escalate = QPushButton("Mark escalated to SEBI…")
        self.btn_escalate.setToolTip("Records the escalation on the alert (asks for confirmation and notes).")
        self.btn_investigate.clicked.connect(lambda: self.view.change_status("investigating"))
        self.btn_close_fp.clicked.connect(lambda: self.view.change_status("closed"))
        self.btn_sar.clicked.connect(self.view.draft_sar)
        self.btn_escalate.clicked.connect(self.view.mark_escalated)
        actions = QHBoxLayout()
        for b in (self.btn_investigate, self.btn_close_fp, self.btn_sar, self.btn_escalate):
            actions.addWidget(b)

        summary = QWidget()
        s = QVBoxLayout(summary)
        for w in (self.sample, self.meta, self.scores, note, QLabel("Why it was flagged"),
                  self.explanation, self.notes):
            s.addWidget(w)
        s.addLayout(actions)

        self.evidence_info = QLabel(
            "The evidence log lists the exact order records behind this alert. "
            "Opening it is recorded in the evidence-access audit log."
        )
        self.evidence_info.setWordWrap(True)
        self.btn_evidence = QPushButton("Load evidence log")
        self.btn_evidence.clicked.connect(self.view.load_evidence)
        self.evidence = QPlainTextEdit()
        self.evidence.setReadOnly(True)
        ev = QWidget()
        e = QVBoxLayout(ev)
        e.addWidget(self.evidence_info)
        e.addWidget(self.btn_evidence)
        e.addWidget(self.evidence, 1)

        self.raw = QPlainTextEdit()
        self.raw.setReadOnly(True)

        self.tabs = QTabWidget()
        self.tabs.addTab(summary, "Summary")
        self.tabs.addTab(ev, "Evidence log")
        self.tabs.addTab(self.raw, "Raw record")

        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(self.tabs, 1)
        self.set_alert(None)

    def set_alert(self, alert) -> None:
        self.alert = alert
        enabled = alert is not None
        for b in (self.btn_investigate, self.btn_close_fp, self.btn_sar, self.btn_escalate, self.btn_evidence):
            b.setEnabled(enabled)
        self.evidence.clear()
        if not alert:
            self.title.setText("Select an alert")
            self.sample.hide()
            for w in (self.meta, self.scores):
                w.setText("")
            self.explanation.clear()
            self.raw.clear()
            return
        self.title.setText(f"{alert['instrument_symbol']} — {alert['pattern_type'].replace('_', ' ')}")
        self.sample.setVisible(bool(alert.get("is_sample_data")))
        self.meta.setText(
            f"Severity: {alert['severity'].upper()}   ·   Status: {alert['status']}   ·   "
            f"Event date: {alert.get('event_date') or '—'}   ·   Seen {alert.get('occurrences') or 1}×   ·   "
            f"Source: {alert.get('source')}"
        )
        ml = alert.get("ml_anomaly_score")
        self.scores.setText(
            f"Rule Score: {alert['score']:.4f}  (statistical heuristic — not a manipulation probability)\n"
            f"ML score: {'—' if ml is None else f'{ml:.4f}'}  "
            f"({'rule only — no ML model' if ml is None else alert.get('score_method')})"
        )
        self.explanation.setPlainText(alert.get("explanation") or "")
        self.raw.setPlainText(json.dumps(alert, indent=2, default=str))

    def set_evidence(self, ev: dict) -> None:
        rows = ev.get("rows") or []
        if not rows:
            self.evidence.setPlainText("No order-level records are linked to this alert.")
            return
        lines = [f"{len(rows)} order records (account IDs as stored; hashed when configured)", ""]
        for r in rows:
            lines.append(
                f"[{r['timestamp']}] {r['account_id']} | {r['side']} | {r['status']} | "
                f"qty {r['quantity']} @ {r['price']} | order {r['exchange_order_id']}"
            )
        lines += ["", ev.get("disclaimer", "")]
        self.evidence.setPlainText("\n".join(lines))


class AlertsView(BaseView):
    key = "alerts"
    auto_refresh = True

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.pending_select = None

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search scrip, pattern or alert ID")
        self.pattern = QComboBox()
        self.pattern.setMinimumWidth(170)
        self.severity = QComboBox()
        self.severity.addItems(["All severities"] + SEVERITIES)
        self.status = QComboBox()
        self.status.addItems(["All statuses"] + STATUSES)
        self.sync = QPushButton("↻ Sync")
        self.sync.clicked.connect(self.refresh)
        for w in (self.search,):
            w.textChanged.connect(self.apply_filters)
        for w in (self.pattern, self.severity, self.status):
            w.currentIndexChanged.connect(self.apply_filters)

        bar = QHBoxLayout()
        bar.addWidget(self.search, 2)
        for w in (self.pattern, self.severity, self.status, self.sync):
            bar.addWidget(w)

        intro = Banner(
            "Unusual-activity flags from OHLCV and option-chain scans. NIRIKSHAK detects "
            "statistical outliers only — it cannot detect order-book layering, circular trading "
            "or spoofing on real data without order/account-level data for all participants."
        )
        self.count_label = QLabel("")

        self.table, self.model, self.proxy = make_table(COLUMNS, decorate=_sample_badge)
        self.table.selectionModel().selectionChanged.connect(self._selected)
        self.table.sortByColumn(EVENT_DATE_COLUMN, Qt.DescendingOrder)
        self.detail = AlertDetail(self)
        self.tables = [("Alerts", self.table)]

        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        layout = QVBoxLayout(self)
        title = QLabel("Alerts")
        title.setObjectName("viewTitle")
        layout.addWidget(title)
        layout.addWidget(intro)
        layout.addLayout(bar)
        layout.addWidget(self.count_label)
        layout.addWidget(split, 1)

    # ── data ─────────────────────────────────────────────────────────────────
    def refresh(self) -> None:
        self.load(alerts_service.list_alerts, page_size=500, include_demo=self.demo,
                  on_result=self._loaded)

    def _loaded(self, result: dict) -> None:
        selected = self.detail.alert["id"] if self.detail.alert else None
        rows = [_prepare(i) for i in result["items"]]
        self.model.set_rows(rows)
        patterns = sorted({r["pattern_type"] for r in rows})
        current = self.pattern.currentText()
        self.pattern.blockSignals(True)
        self.pattern.clear()
        self.pattern.addItems(["All patterns"] + patterns)
        if current in patterns:
            self.pattern.setCurrentText(current)
        self.pattern.blockSignals(False)
        self.apply_filters()
        if self.pending_select:
            self.select_alert(self.pending_select)
            self.pending_select = None
        elif selected:
            match = next((r for r in rows if r["id"] == selected), None)
            self.detail.set_alert(match)

    def select_alert(self, alert_id: str) -> bool:
        for r in range(self.proxy.rowCount()):
            if self.proxy.source_row(r)["id"] == alert_id:
                self.table.selectRow(r)
                return True
        return False

    def apply_filters(self) -> None:
        q = self.search.text().strip().lower()
        pat = self.pattern.currentText() if self.pattern.currentIndex() > 0 else ""
        sev = self.severity.currentText() if self.severity.currentIndex() > 0 else ""
        st = self.status.currentText() if self.status.currentIndex() > 0 else ""

        def keep(r):
            return ((not q or q in (r["instrument_symbol"] + r["pattern_type"] + r["id"]).lower())
                    and (not pat or r["pattern_type"] == pat)
                    and (not sev or r["severity"] == sev)
                    and (not st or r["status"] == st))

        self.proxy.set_predicate(keep)
        shown, total = self.proxy.rowCount(), self.model.rowCount()
        self.count_label.setText(
            f"{shown} of {total} alerts" + ("  ·  demo mode: synthetic rows included and labelled SAMPLE DATA"
                                            if self.demo else "")
        )

    def _selected(self, *_):
        rows = self.table.selectionModel().selectedRows()
        self.detail.set_alert(self.proxy.source_row(rows[0].row()) if rows else None)

    # ── actions ──────────────────────────────────────────────────────────────
    def change_status(self, new_status: str) -> None:
        alert = self.detail.alert
        if not alert:
            return
        notes = self.detail.notes.text().strip()
        self.load(alerts_service.update_status, alert["id"], new_status, notes,
                  on_result=self._status_changed)

    def _status_changed(self, updated) -> None:
        self.detail.notes.clear()
        self.detail.set_alert(_prepare(updated.model_dump(mode="json")))
        self.refresh()

    def load_evidence(self) -> None:
        if self.detail.alert:
            self.load(alerts_service.get_evidence_log, self.detail.alert["id"], accessed_by="desktop",
                      on_result=lambda ev: self.detail.set_evidence(ev.model_dump()))

    def draft_sar(self) -> None:
        """Build the draft for viewing/export only — the alert is not changed."""
        alert = self.detail.alert
        if alert:
            self.load(alerts_service.generate_sar_draft, alert["id"],
                      on_result=lambda sar: self.show_sar(sar.model_dump()))

    def ask_escalation(self, alert: dict):
        """Confirmation + notes. Returns the notes (possibly "") or None if cancelled."""
        from desktop.dialogs.escalate_dialog import EscalateDialog
        dlg = EscalateDialog(alert, self)
        return dlg.notes() if dlg.exec() else None

    def mark_escalated(self) -> None:
        alert = self.detail.alert
        if not alert:
            return
        notes = self.ask_escalation(alert)
        if notes is None:
            return
        self.load(alerts_service.mark_escalated, alert["id"], notes=notes, actor="desktop analyst",
                  on_result=self._status_changed)

    def show_sar(self, sar: dict) -> None:
        from desktop.dialogs.sar_dialog import SarDialog
        SarDialog(sar, self).exec()
