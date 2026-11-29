"""
One screen per sidebar entry. Phase 1: empty stubs that name what each
screen will show; Phase 2 replaces each with the real view.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

# (key, sidebar label, what the screen shows) — the 9 HTML dashboard sections + Normality (C), Briefing/Lab (F)
VIEWS = [
    ("home", "Home", "Open alerts by severity, last scan, active detectors, recent alerts."),
    ("watchlist", "Watchlist", "Instruments being scanned and the last result per symbol."),
    ("alerts", "Alerts", "Filterable alert table, explanation, evidence log and status changes."),
    ("instruments", "Instruments", "Instrument table and detail."),
    ("detectors", "Detectors", "Each detector, its data source, live vs synthetic-only, and thresholds."),
    ("backtest", "Backtest", "Backtest results, including the cases that could not be tested."),
    ("sources", "Sources", "Data-source health."),
    ("audit", "Audit", "Evidence-access audit log."),
    ("system", "System", "Engineering health, database stats and scheduler controls."),
    ("normality", "Normality", "Per-instrument baselines, peer group and today's residuals (L1)."),
    ("briefing", "Daily Briefing", "Today's ranked case list, regime, data quality, model update."),
    ("modellab", "Model Lab", "Champion vs challenger metrics over time; shadow learned baselines."),
    ("review", "Review Queue", "Open alerts to review, most uncertain first; write verdicts the AI learns from."),
    ("nearmiss", "Near-misses", "Random sample of near-misses (checks that almost fired) to review."),
    ("sebi", "SEBI Import", "Import SEBI order outcomes as verdicts; preview matches and unmatched rows."),
    ("aiknowledge", "AI Knowledge", "Knowledge-base timeline, diff, rollback, freeze and export."),
    ("thresholds", "Threshold Proposals", "Pending threshold changes with evidence; approve or reject."),
    ("aihealth", "AI Health", "Verdicts per pattern, active models, ensemble weights, metrics, drift."),
    ("emerging", "Emerging Patterns", "Clusters of unexplained anomalies; name and promote, or dismiss."),
]


class StubView(QWidget):
    def __init__(self, key: str, title: str, description: str, parent=None):
        super().__init__(parent)
        self.setObjectName(f"view_{key}")
        layout = QVBoxLayout(self)
        heading = QLabel(title)
        heading.setObjectName("viewTitle")
        body = QLabel(f"{description}\n\nThis screen is not built yet (Phase 2).")
        body.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(body)
        layout.addStretch(1)
        layout.setAlignment(Qt.AlignTop)
