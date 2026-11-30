"""
Daily Briefing (shown on app open) and Model Lab (architecture Phase F).
Everything shown is read from the KB written by the daily loop.
"""
from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from desktop import theme
from desktop.views.base import BaseView
from desktop.widgets.common import StatTile, make_table

CASE_COLUMNS = [
    ("symbol", "Instrument", "text"),
    ("case_priority", "Case priority", "float"),
    ("priority_from", "Priority from", "text"),
    ("anomaly_score", "Anomaly rank score (0–1)", "float"),
    ("anomaly_z", "Anomaly z (L3)", "float"),
    ("detectors", "Public-data detectors", "text"),
    ("top_features", "Most unusual features", "text"),
]
LAB_COLUMNS = [
    ("day", "Day", "text"),
    ("decision", "Decision", "text"),
    ("recall_champion", "Medium recall@100 champion", "float"),
    ("recall_challenger", "challenger", "float"),
    ("false_alert_champion", "Quiet-day false alerts champion", "float"),
    ("false_alert_challenger", "challenger", "float"),
    ("cases_today", "Cases", "int"),
    ("reasons", "Why", "text"),
]
SYNTHETIC_NOTE = ("Benchmark numbers come from synthetic injections into real data (SYNTHETIC), sized at 3σ / 5σ / "
                  "8σ of each feature's real spread that day: a daily regression test of the models, not a measure "
                  "of real-world accuracy. Promotion uses medium (5σ) recall@100 only. Pinning is an EOD "
                  "approximation of intraday pinning: reported, not used for promotion.")


def _platform():
    from app.platform.profile import get_platform
    return get_platform()


def _brief():
    from app.services.daily_service import latest_briefing
    return latest_briefing(_platform())


def _run_cycle():
    from app.services.daily_service import run_daily_cycle
    return run_daily_cycle(_platform())


def _lab():
    from app.services.daily_service import model_lab
    return model_lab(_platform())


def _join(rows, key):
    return [{**r, key: ", ".join(r.get(key) or []) or "—"} for r in rows]


class BriefingView(BaseView):
    key = "briefing"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("Daily Briefing")
        title.setObjectName("viewTitle")
        self.run_btn = QPushButton("Run daily cycle")
        self.run_btn.setToolTip("Ingest today's public files, score with the champion, build and test the "
                                "challenger, promote or keep the champion. Nothing is sent anywhere.")
        self.run_btn.clicked.connect(self.run_cycle)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.run_btn)
        self.t_day, self.t_quality = StatTile("Day"), StatTile("Data quality")
        self.t_regime, self.t_model = StatTile("Market regime"), StatTile("Model update")
        tiles = QHBoxLayout()
        for t in (self.t_day, self.t_quality, self.t_regime, self.t_model):
            tiles.addWidget(t)
        self.reasons = QLabel("")
        self.reasons.setWordWrap(True)
        self.table, self.model, _ = make_table(CASE_COLUMNS)
        self.note = QLabel(SYNTHETIC_NOTE + " Case priority is an interim transparent formula "
                           "(coverage-weighted daily percentile of the anomaly models + strongest detector score); "
                           "public-data cases are patterns, not proof.")
        self.note.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addLayout(tiles)
        layout.addWidget(self.reasons)
        layout.addWidget(QLabel("Today's ranked case list"))
        layout.addWidget(self.table, 1)
        layout.addWidget(self.note)
        self.tables = [("Daily case list", self.table)]

    def refresh(self) -> None:
        self.run(_brief, self._loaded)

    def run_cycle(self) -> None:
        self.run_btn.setEnabled(False)
        self.reasons.setText("Running the daily cycle…")
        self.run(_run_cycle, self._ran)

    def _ran(self, brief):
        self.run_btn.setEnabled(True)
        if brief.get("skipped"):                # claimed by / finished in another process, or lease held
            self.refresh()
            self.reasons.setText(brief["reasons"][0])
            return
        self._loaded(brief)

    def _loaded(self, b) -> None:
        if b and b.get("skipped"):
            return
        if not b:
            for t in (self.t_day, self.t_quality, self.t_regime, self.t_model):
                t.set("—", "no daily cycle has run yet")
            self.reasons.setText("No briefing yet. Run the daily cycle (or let the scheduler run it after NSE "
                                 "publishes the end-of-day files).")
            self.model.set_rows([])
            return
        self.t_day.set(b["day"], f"generated {b['generated_at'][:16].replace('T', ' ')} UTC")
        q = b["data_quality"]
        self.t_quality.set(q, "L0 quality gate", "mkt.up" if q == "ok" else "warn.amber")
        self.t_regime.set(b.get("drift", {}).get("regime", "—"), b.get("drift", {}).get("calendar_key", ""))
        d = b["decision"]
        self.t_model.set({"promoted": "challenger promoted", "rejected": "champion kept"}.get(d, d.replace("_", " ")),
                         "champion / challenger", "mkt.up" if d == "promoted" else "warn.amber")
        self.reasons.setText("Why: " + ("; ".join(b["reasons"]) if b["reasons"] else "the challenger was not worse "
                                        "than the champion on any check."))
        from app.services.ai_service import breakdown_text
        cases = [{**c, "priority_from": breakdown_text(c.get("priority_breakdown") or {})} for c in b["cases"]]
        self.model.set_rows(_join(_join(cases, "detectors"), "top_features"))


class ModelLabView(BaseView):
    key = "modellab"

    def __init__(self, ctx, parent=None):
        import pyqtgraph as pg

        super().__init__(ctx, parent)
        title = QLabel("Model Lab")
        title.setObjectName("viewTitle")
        refresh = QPushButton("↻ Refresh")
        refresh.clicked.connect(self.refresh)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(refresh)
        self.plot = pg.PlotWidget(background=None)
        self.plot.setTitle("Medium-strength recall@100 (SYNTHETIC): champion (grey) vs challenger (blue)",
                           color=theme.css("text.secondary"))
        self.plot.setMinimumHeight(160)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.shadow = QLabel("")
        self.shadow.setWordWrap(True)
        self.table, self.model, _ = make_table(LAB_COLUMNS)
        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addWidget(self.summary)
        layout.addWidget(self.plot, 1)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.shadow)
        note = QLabel(SYNTHETIC_NOTE)
        note.setWordWrap(True)              # unwrapped, it forced every screen to ~2,000 px minimum width
        layout.addWidget(note)
        self.tables = [("Champion vs challenger", self.table)]

    def refresh(self) -> None:
        self.run(_lab, self._loaded)

    def _loaded(self, d: dict) -> None:
        import pyqtgraph as pg

        days = d["days"]
        promoted = sum(x["decision"] == "promoted" for x in days)
        self.summary.setText(f"{len(days)} daily cycle(s) shown: {promoted} promoted, {len(days) - promoted} kept "
                             f"the champion. KB versions: {d['kb_versions']}.")
        self.model.set_rows([{**x, "reasons": "; ".join(x.get("reasons") or []) or "—"} for x in reversed(days)])
        self.plot.clear()
        nan = float("nan")
        x = list(range(len(days)))
        for key, colour in (("recall_champion", "series.baseline"), ("recall_challenger", "series.teal")):
            y = [nan if v.get(key) is None else v[key] for v in days]
            self.plot.plot(x, y, pen=pg.mkPen(theme.color(colour), width=2), connect="finite")
        s = d["shadow"]
        self.shadow.setText(
            f"Learned baselines in live scans (shadow, not acted on): {s['checks']} basis checks logged, "
            f"{s['with_l1_baseline']} with an L1 baseline; both fired {s['both_fired']}, only fixed "
            f"{s['only_fixed_fired']}, only learned {s['only_l1_fired']}. {s['note']}")
