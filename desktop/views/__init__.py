"""
One screen per sidebar entry. Phase 1: empty stubs that name what each
screen will show; Phase 2 replaces each with the real view.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

# (key, sidebar label, what the screen shows), in sidebar order (NIRIKSHAK_UI_REDESIGN.md §5)
VIEWS = [
    # MONITOR
    ("home", "Home", "Open alerts by severity, last scan, active detectors, recent alerts."),
    ("watchlist", "Watchlist", "Instruments being scanned and the last result per symbol."),
    ("alerts", "Alerts", "Filterable alert table, explanation, evidence log and status changes."),
    ("briefing", "Daily Briefing", "Today's ranked case list, regime, data quality, model update."),
    # INVESTIGATE
    ("review", "Review Queue", "Open alerts to review, most uncertain first; write verdicts the AI learns from."),
    ("instruments", "Instruments", "Instrument table and detail."),
    ("network", "Network Map", "Links between entities and stocks in exchange and SEBI disclosures."),
    ("fingerprints", "Fingerprint Library", "Past confirmed cases that today's stocks are compared with."),
    ("forecast", "Risk Forecast", "Which stocks look most exposed over the next 30 and 90 days, and why."),
    ("normality", "Normality", "Per-instrument baselines, peer group and today's residuals (L1)."),
    ("nearmiss", "Near-misses", "Random sample of near-misses (checks that almost fired) to review."),
    ("emerging", "Emerging Patterns", "Clusters of unexplained anomalies; name and promote, or dismiss."),
    # AI
    ("aihealth", "AI Health", "Verdicts per pattern, active models, ensemble weights, metrics, drift."),
    ("aiknowledge", "AI Knowledge", "Knowledge-base timeline, diff, rollback, freeze and export."),
    ("modellab", "Model Lab", "Champion vs challenger metrics over time."),
    ("thresholds", "Threshold Proposals", "Pending threshold changes with evidence; approve or reject."),
    # DATA & SYSTEM
    ("sources", "Sources", "Data-source health."),
    ("detectors", "Detectors", "Each detector, its data source, live vs synthetic-only, and thresholds."),
    ("backtest", "Backtest", "Backtest results, including the cases that could not be tested."),
    ("sebi", "SEBI Import", "Review published SEBI orders and import their outcomes as verdicts."),
    ("audit", "Audit", "Evidence-access audit log."),
    ("system", "System", "Engineering health, database stats and scheduler controls."),
]
GROUPS = [("MONITOR", ("home", "watchlist", "alerts", "briefing")),
          ("INVESTIGATE", ("review", "instruments", "network", "fingerprints", "forecast", "normality", "nearmiss", "emerging")),
          ("AI", ("aihealth", "aiknowledge", "modellab", "thresholds")),
          ("DATA & SYSTEM", ("sources", "detectors", "backtest", "sebi", "audit", "system"))]
GROUP_OF = {k: g for g, ks in GROUPS for k in ks}
ICONS = {"home": "house", "watchlist": "eye", "alerts": "bell", "briefing": "newspaper", "review": "inbox",
         "instruments": "chart-candlestick", "network": "share-2", "fingerprints": "fingerprint", "forecast": "cloud-lightning", "normality": "activity", "nearmiss": "crosshair",
         "emerging": "sparkles", "aihealth": "heart-pulse", "aiknowledge": "brain", "modellab": "flask-conical",
         "thresholds": "sliders-horizontal", "sources": "database", "detectors": "radar", "backtest": "history",
         "sebi": "gavel", "audit": "shield-check", "system": "settings"}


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
