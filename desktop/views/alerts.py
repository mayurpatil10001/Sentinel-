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
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from app.alerts.manager import allowed_transitions
from app.services import alerts_service
from app.services.ai_service import TOOLTIP as AI_TOOLTIP, ai_label
from app.services.verdict_service import config as _ai_config
from desktop.views.base import BaseView
from desktop.views.investigation import InvestigationPanel
from desktop.widgets.common import make_table
from desktop.widgets.components import InfoBanner

ASSESSMENT = "Statistical outlier — not a finding of manipulation"
_MIN_VERDICTS = _ai_config()["cold_start"]["min_verdicts"]

COLUMNS = [
    ("instrument_symbol", "Scrip", "text"),
    ("pattern_label", "Pattern", "text"),
    ("severity", "Severity", "severity"),
    ("score", "Rule Score", "float3"),
    ("ml_label", "ML score", "text"),
    ("ai_label", "AI", "text"),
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


def _sar(db, alert_id: str) -> dict:
    """The draft for the screen, plus the text with names as tokens for copying and saving."""
    from app.services import presentation_service
    sar = alerts_service.generate_sar_draft(db, alert_id).model_dump()
    return {**sar, "tokenised": presentation_service.masker(db)(sar.get("text_document") or "")}


def _alerts(db, demo: bool) -> dict:
    from app.services.ai_service import readiness_by_pattern
    return {**alerts_service.list_alerts(db, page_size=500, include_demo=demo), "readiness": readiness_by_pattern(db)}


def _prepare(item: dict, readiness: dict | None = None) -> dict:
    row = dict(item)
    row["pattern_label"] = item["pattern_type"].replace("_", " ")
    row["ml_label"] = "— (removed legacy model)" if item.get("legacy_ml_score") else "—"   # no ML model exists
    if (item.get("occurrences") or 1) > 1:
        row["pattern_label"] += f"  ({item['occurrences']}×)"
    row["assessment"] = ASSESSMENT
    row["accounts_n"] = len(item.get("accounts_involved") or [])
    row["ai_label"] = ai_label(item.get("ai_probability"), item.get("ai_status"), item.get("ai_trained_n"),
                               item.get("ai_kb_version"), _MIN_VERDICTS,
                               (readiness or {}).get(item["pattern_type"], (readiness or {}).get(None)))
    tip = AI_TOOLTIP.format(n=item.get("ai_trained_n") or 0)
    if "synthetic/demo" in (item.get("ai_explanation") or ""):
        tip += " Trained on synthetic/demo verdicts."
    row["_tip_ai_label"] = tip + " AI = estimated probability an analyst/SEBI would confirm."
    return row


def _sample_badge(row: dict, key: str):
    return "SAMPLE DATA" if key == "instrument_symbol" and row.get("is_sample_data") else None


WHY_DISABLED = {
    "investigating": "Only from 'open' (or 'closed' → reopen first).",
    "escalated": "Only from 'investigating' — mark it under investigation first.",
    "closed": "Already closed.",
    "open": "Only a closed alert can be reopened.",
}


class AlertDetail(InvestigationPanel):
    """The investigation page with the alert workflow as a sticky action bar."""

    def __init__(self, view, parent=None):
        self.btn_investigate = QPushButton("Investigate…  I")
        self.btn_investigate.setToolTip("Mark under investigation (asks for a reason).")
        self.btn_close = QPushButton("Close…  C")
        self.btn_close.setToolTip("Asks for the outcome: confirmed manipulation / false positive / inconclusive.")
        self.btn_sar = QPushButton("Draft SAR  G")
        self.btn_sar.setToolTip("Generate a draft SAR: view, copy or save a draft. Does not change the alert.")
        self.btn_escalate = QPushButton("Escalate…  E")
        self.btn_reopen = QPushButton("Reopen…  R")
        self.btn_investigate.setObjectName("primary")
        self.btn_investigate.clicked.connect(lambda: view.change_status("investigating"))
        self.btn_escalate.clicked.connect(lambda: view.change_status("escalated"))
        self.btn_close.clicked.connect(lambda: view.change_status("closed"))
        self.btn_reopen.clicked.connect(lambda: view.change_status("open"))
        self.btn_sar.clicked.connect(view.draft_sar)
        self.status_buttons = {"investigating": self.btn_investigate, "escalated": self.btn_escalate,
                               "closed": self.btn_close, "open": self.btn_reopen}
        bar = QFrame()
        bar.setObjectName("card")
        outer = QVBoxLayout(bar)
        outer.setContentsMargins(12, 8, 12, 8)
        outer.setSpacing(4)
        bl = QHBoxLayout()
        for b in (self.btn_investigate, self.btn_close, self.btn_sar, self.btn_escalate, self.btn_reopen):
            bl.addWidget(b)
        bl.addStretch(1)
        outer.addLayout(bl)
        self.workflow = QLabel("Every status change needs a reason (≥ 20 characters); closing needs an outcome.")
        self.workflow.setObjectName("muted")
        self.workflow.setWordWrap(True)              # wraps instead of setting the window's minimum width
        outer.addWidget(self.workflow)
        super().__init__(view, bar, parent)
        self.btn_evidence = QPushButton("Load evidence log")
        self.btn_evidence.clicked.connect(view.load_evidence)
        self.evidence_row.addWidget(self.btn_evidence)
        self.evidence_row.addStretch(1)
        self.raw = QPlainTextEdit()          # kept for the raw record (not shown; exported with the row)
        self.set_alert(None)

    def set_alert(self, alert) -> None:
        super().set_alert(alert)
        if not hasattr(self, "btn_evidence"):
            return
        allowed = allowed_transitions(alert.get("status")) if alert else ()
        for status, b in self.status_buttons.items():
            b.setEnabled(status in allowed)
            b.setToolTip("" if status in allowed or not alert else WHY_DISABLED[status])
        for b in (self.btn_sar, self.btn_evidence):
            b.setEnabled(alert is not None)
        self.raw.setPlainText(json.dumps(alert, indent=2, default=str) if alert else "")


class AlertsView(BaseView):
    key = "alerts"
    auto_refresh = True

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.pending_select = None

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search scrip, pattern or alert ID")
        self.crumb = ""
        self.pattern = QComboBox()
        self.pattern.setMinimumWidth(170)
        self.severity = QComboBox()
        self.severity.addItems(["All severities"] + SEVERITIES)
        self.status = QComboBox()
        self.status.addItems(["All statuses"] + STATUSES)
        self.source = QComboBox()
        self.source.addItem("All sources")
        self.source.setToolTip("eod_daily = the day's Daily Case List (top 20) promoted to alerts.")
        self.sync = QPushButton("↻ Sync")
        self.sync.clicked.connect(self.refresh)
        for w in (self.search,):
            w.textChanged.connect(self.apply_filters)
        for w in (self.pattern, self.severity, self.status, self.source):
            w.currentIndexChanged.connect(self.apply_filters)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        bar.addWidget(self.search, 2)
        for w in (self.pattern, self.severity, self.status, self.source, self.sync):
            bar.addWidget(w)
        self.active_chips = QHBoxLayout()           # active filters as removable chips
        self.active_chips.setSpacing(6)

        intro = InfoBanner(
            "Unusual-activity flags from OHLCV and option-chain scans. NIRIKSHAK detects "
            "statistical outliers only — it cannot detect order-book layering, circular trading "
            "or spoofing on real data without order/account-level data for all participants."
        )
        self.count_label = QLabel("")
        self.count_label.setObjectName("muted")
        self.count_label.setWordWrap(True)

        self.table, self.model, self.proxy = make_table(COLUMNS, decorate=_sample_badge,
                                                        empty_text="No alerts match these filters.")
        self.table.selectionModel().selectionChanged.connect(self._selected)
        self.table.sortByColumn(EVENT_DATE_COLUMN, Qt.DescendingOrder)
        self.detail = AlertDetail(self)
        self.tables = [("Alerts", self.table)]

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.count_label)
        ll.addWidget(self.table, 1)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 4)                 # table 40 %, investigation page 60 %
        split.setStretchFactor(1, 6)
        split.setSizes([400, 600])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 12)
        layout.setSpacing(10)
        layout.addWidget(intro)
        layout.addLayout(bar)
        layout.addLayout(self.active_chips)
        layout.addWidget(split, 1)
        for key, status in (("I", "investigating"), ("C", "closed"), ("E", "escalated"), ("R", "open")):
            QShortcut(QKeySequence(key), self.detail, activated=lambda s=status: self.change_status(s),
                      context=Qt.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence("G"), self.detail, activated=self.draft_sar, context=Qt.WidgetWithChildrenShortcut)

    # ── data ─────────────────────────────────────────────────────────────────
    def refresh(self) -> None:
        # Workers can finish out of order; only the newest refresh may update the screen,
        # or a list read before a status change would put the old status back.
        self._refresh_seq = seq = getattr(self, "_refresh_seq", 0) + 1
        self.load(_alerts, self.demo, on_result=lambda r: seq == self._refresh_seq and self._loaded(r))

    def _loaded(self, result: dict) -> None:
        selected = self.detail.alert["id"] if self.detail.alert else None
        rows = [_prepare(i, result.get("readiness")) for i in result["items"]]
        self.model.set_rows(rows)
        patterns = sorted({r["pattern_type"] for r in rows})
        current = self.pattern.currentText()
        self.pattern.blockSignals(True)
        self.pattern.clear()
        self.pattern.addItems(["All patterns"] + patterns)
        if current in patterns:
            self.pattern.setCurrentText(current)
        self.pattern.blockSignals(False)
        sources = sorted({r["source"] for r in rows})
        cur_src = self.source.currentText()
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItems(["All sources"] + sources)
        if cur_src in sources:
            self.source.setCurrentText(cur_src)
        self.source.blockSignals(False)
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
        src = self.source.currentText() if self.source.currentIndex() > 0 else ""

        def keep(r):
            return ((not q or q in (r["instrument_symbol"] + r["pattern_type"] + r["id"]).lower())
                    and (not pat or r["pattern_type"] == pat)
                    and (not sev or r["severity"] == sev)
                    and (not st or r["status"] == st)
                    and (not src or r["source"] == src))

        self.proxy.set_predicate(keep)
        self._chips([(self.pattern, pat), (self.severity, sev), (self.status, st), (self.source, src),
                     (self.search, q)])
        shown, total = self.proxy.rowCount(), self.model.rowCount()
        self.count_label.setText(
            f"{shown} of {total} alerts" + ("  ·  demo mode: synthetic rows included and labelled SAMPLE DATA"
                                            if self.demo else "")
        )

    def _chips(self, active) -> None:
        while self.active_chips.count():
            w = self.active_chips.takeAt(0).widget()
            if w:
                w.deleteLater()
        for widget, value in active:
            if not value:
                continue
            b = QPushButton(f"{value}  ✕")
            b.setObjectName("chip")
            b.setToolTip("Remove this filter")
            b.clicked.connect(lambda _=False, wd=widget: wd.clear() if isinstance(wd, QLineEdit)
                              else wd.setCurrentIndex(0))
            self.active_chips.addWidget(b)
        self.active_chips.addStretch(1)

    def _selected(self, *_):
        rows = self.table.selectionModel().selectedRows()
        alert = self.proxy.source_row(rows[0].row()) if rows else None
        self.detail.set_alert(alert)
        if hasattr(self.ctx, "set_crumb"):
            self.ctx.set_crumb(self, f"Alerts › {alert['instrument_symbol']} · "
                                     f"{alert['pattern_type'].replace('_', ' ')}" if alert else "")
        if alert:
            self.load_history(alert["id"])

    def load_history(self, alert_id: str) -> None:
        self.load(alerts_service.list_status_events, alert_id,
                  on_result=lambda ev: self.detail.alert and self.detail.alert["id"] == alert_id
                  and self.detail.set_history(ev))

    # ── actions ──────────────────────────────────────────────────────────────
    def ask_status(self, alert: dict, new_status: str):
        """Reason (+ outcome when closing). Returns (reason, outcome) or None if cancelled."""
        from desktop.dialogs.status_dialog import StatusDialog
        dlg = StatusDialog(alert, new_status, self)
        return (dlg.reason(), dlg.outcome()) if dlg.exec() else None

    def change_status(self, new_status: str) -> None:
        alert = self.detail.alert
        if not alert or new_status not in allowed_transitions(alert.get("status")):
            return
        answer = self.ask_status(alert, new_status)
        if answer is None:
            return
        reason, outcome = answer
        if new_status == "escalated":
            self.load(alerts_service.mark_escalated, alert["id"], notes=reason, actor="desktop analyst",
                      on_result=self._status_changed)
        else:
            self.load(alerts_service.update_status, alert["id"], new_status, reason,
                      actor="desktop analyst", outcome=outcome, on_result=self._status_changed)

    def _status_changed(self, updated) -> None:
        alert = _prepare(updated.model_dump(mode="json"))
        self.detail.set_alert(alert)
        self.load_history(alert["id"])
        self.refresh()

    def load_evidence(self) -> None:
        if self.detail.alert:
            self.load(alerts_service.get_evidence_log, self.detail.alert["id"], accessed_by="desktop",
                      on_result=lambda ev: self.detail.set_evidence(ev.model_dump()))

    def draft_sar(self) -> None:
        """Build the draft for viewing/export only — the alert is not changed."""
        alert = self.detail.alert
        if alert:
            self.load(_sar, alert["id"], on_result=self.show_sar)

    def show_sar(self, sar: dict) -> None:
        from desktop.dialogs.sar_dialog import SarDialog
        SarDialog(sar, self).exec()
