"""
Sources (data-source health) and Audit (evidence-access log).

Dropped from the HTML: "Resilience: exponential backoff with local parquet
cache" on every source (not true for all), and the Audit pane's
"cryptographic / immutable / legal admissibility" claims and its
"✓ SHA-256 Validated" column — rows are plain database records.
"""
from datetime import datetime, timezone

from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from app.services import audit_service, system_service
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, StatTile, make_table

SOURCE_COLUMNS = [
    ("source", "Source", "text"),
    ("circuit_state", "Circuit", "text"),
    ("health", "Health", "text"),
    ("failures", "Consecutive failures", "text"),
    ("cooldown_seconds", "Cooldown (s)", "int"),
    ("last_success", "Last successful fetch", "text"),
    ("description", "Description", "text"),
    ("note", "Note", "text"),
]
AUDIT_COLUMNS = [
    ("accessed_at", "Accessed at (UTC)", "datetime"),
    ("accessed_by", "Accessed by", "text"),
    ("alert_id", "Alert", "text"),
    ("evidence_row_count", "Order records", "int"),
    ("ids", "Account IDs shown", "text"),
    ("source_ip", "Source IP", "text"),
]


def source_rows(data: dict) -> list:
    rows = []
    for s in data.get("sources") or []:
        ts = s.get("last_successful_fetch")
        rows.append({
            **s,
            "health": ("not integrated" if s.get("circuit_state") == "NOT_INTEGRATED"
                       else "degraded" if s.get("degraded") else "ok"),
            "failures": ("—" if s.get("consecutive_failures") is None
                         else f"{s['consecutive_failures']} / {s.get('failure_threshold')}"),
            "last_success": (datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                             if isinstance(ts, (int, float)) else "never (this process)"),
            "note": s.get("note") or "",
        })
    return rows


class SourcesView(BaseView):
    key = "sources"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("Sources")
        title.setObjectName("viewTitle")
        refresh = QPushButton("↻ Check circuit states")
        refresh.clicked.connect(self.refresh)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(refresh)
        self.overall = StatTile("Overall data-source health")
        self.table, self.model, _ = make_table(SOURCE_COLUMNS)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addWidget(self.overall)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.note)
        self.tables = [("Data sources", self.table)]

    def refresh(self) -> None:
        self.run(system_service.data_sources, self._loaded)

    def _loaded(self, data: dict) -> None:
        health = data.get("overall_health", "unknown")
        self.overall.set(health, "circuit breakers of the integrated sources",
                         "#e3b341" if health != "ok" else "#3fb950")
        self.model.set_rows(source_rows(data))
        self.note.setText(data.get("note", ""))


class AuditView(BaseView):
    key = "audit"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("Audit")
        title.setObjectName("viewTitle")
        self.alert_filter = QLineEdit()
        self.alert_filter.setPlaceholderText("Filter by alert ID (exact)")
        self.alert_filter.returnPressed.connect(self.refresh)
        refresh = QPushButton("↻ Refresh")
        refresh.clicked.connect(self.refresh)
        bar = QHBoxLayout()
        bar.addWidget(self.alert_filter, 1)
        bar.addWidget(refresh)
        self.count = QLabel("")
        self.table, self.model, _ = make_table(AUDIT_COLUMNS)
        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(Banner(
            "Evidence-access log: one row each time an alert's order-level evidence was opened "
            "(API or desktop), with who opened it and whether raw or hashed account IDs were shown. "
            "Rows are ordinary database records written by the app."))
        layout.addLayout(bar)
        layout.addWidget(self.count)
        layout.addWidget(self.table, 1)
        self.tables = [("Evidence access log", self.table)]

    def refresh(self) -> None:
        self.load(audit_service.list_evidence_access, alert_id=self.alert_filter.text().strip() or None,
                  page_size=500, on_result=self._loaded)

    def _loaded(self, data: dict) -> None:
        rows = [{**r, "ids": "raw" if r.get("used_raw_ids") else "hashed"} for r in data["items"]]
        self.model.set_rows(rows)
        shown = len(rows)
        self.count.setText(f"{shown} of {data['total']} records" + (" (newest 500)" if data["total"] > shown else ""))
