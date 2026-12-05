"""
Daily Briefing (shown on app open) and Model Lab (architecture Phase F).
Everything shown is read from the KB written by the daily loop.
"""
from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from app.nirikshak_ai.forecast import DISCLAIMER as FORECAST_DISCLAIMER
from app.nirikshak_ai.network import DISCLAIMER
from desktop import theme
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, make_table
from desktop.widgets.components import (
    CardList, EmptyState, InfoBanner, KpiTile, Segmented, card, pill, section_label,
)

CASE_COLUMNS = [
    ("symbol", "Instrument", "text"),
    ("case_priority", "Case priority (rank in day)", "float3"),
    ("fused_score", "Fused score", "float3"),
    ("priority_from", "Priority from", "text"),
    ("anomaly_score", "Anomaly rank score (0–1)", "float3"),
    ("anomaly_z", "Anomaly z (L3)", "z"),
    ("detectors", "Public-data detectors", "text"),
    ("top_features", "Most unusual features", "text"),
]
LAB_COLUMNS = [
    ("day", "Day", "text"),
    ("decision", "Decision", "text"),
    ("recall_champion", "Medium recall@100 champion", "float3"),
    ("recall_challenger", "challenger", "float3"),
    ("false_alert_champion", "Quiet-day false alerts champion", "float3"),
    ("false_alert_challenger", "challenger", "float3"),
    ("cases", "Cases", "int"),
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


def _warm_start():
    from app.services.daily_service import warm_start
    return warm_start(_platform())


def _warm_start_needed() -> bool:
    from app.services.daily_service import warm_start_status
    return warm_start_status(_platform())["needed"]


def _lab():
    from app.services.daily_service import model_lab
    return model_lab(_platform())


def _join(rows, key):
    return [{**r, key: ", ".join(r.get(key) or []) or "—"} for r in rows]


class CaseCard(QFrame):
    """One ranked case of the daily list: rank, symbol, priority (and where it comes from), anomaly z,
    the public-data detectors that fired and the most unusual features."""

    def __init__(self, rank: int, c: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(8)
        num = QLabel(f"#{rank}")
        num.setObjectName("mono")
        sym = QLabel(c.get("symbol") or "—")
        sym.setObjectName("cardTitle")
        top.addWidget(num)
        top.addWidget(sym)
        for d in (c.get("detectors") or [])[:3]:
            top.addWidget(pill(str(d).replace("_", " ")))
        top.addStretch(1)
        z = c.get("anomaly_z")
        score = QLabel(f"priority {c.get('case_priority') or 0:.2f}" + (f"   z {z:+.1f}" if z is not None else ""))
        score.setObjectName("mono")
        score.setToolTip("case priority from: " + (c.get("priority_from") or "—"))
        top.addWidget(score)
        lay.addLayout(top)
        feats = ", ".join(c.get("top_features") or []) or "—"
        why = QLabel(f"Most unusual: {feats}")
        why.setObjectName("viewSubtitle")
        why.setWordWrap(True)
        lay.addWidget(why)
        src = QLabel("priority from " + (c.get("priority_from") or "—"))
        src.setObjectName("muted")
        src.setWordWrap(True)
        lay.addWidget(src)


def _section(title: str, hint: str, disclaimer: Banner) -> tuple:
    """A short text card with its disclaimer, hidden while there is nothing to say."""
    frame, lay = card(title, hint=hint)
    text = QLabel("")
    text.setWordWrap(True)
    lay.addWidget(text)
    lay.addWidget(disclaimer)
    frame.hide()
    return frame, text


class BriefingView(BaseView):
    key = "briefing"
    TOP_N = 20

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.run_btn = QPushButton("Run daily cycle")
        self.run_btn.setObjectName("primary")
        self.run_btn.setToolTip("Ingest today's public files, score with the champion, build and test the "
                                "challenger, promote or keep the champion. Nothing is sent anywhere.")
        self.run_btn.clicked.connect(self.run_cycle)
        self.warm_btn = QPushButton("Warm start from backfill")
        self.warm_btn.setToolTip("Teach the anomaly models from the last 250 stored trading days. Writes no alerts.")
        self.warm_btn.clicked.connect(self.warm_start)
        self.warm_btn.hide()
        # today's story
        self.story = QLabel("…")
        self.story.setObjectName("viewSubtitle")
        self.story.setWordWrap(True)
        head = QHBoxLayout()
        head.addWidget(self.story, 1)
        head.addWidget(self.warm_btn)
        head.addWidget(self.run_btn)
        self.t_day, self.t_quality = KpiTile("Day"), KpiTile("Data quality")
        self.t_regime = KpiTile("Market regime")
        self.t_model = KpiTile("Model update", ai=True)          # gold: what the models learned today
        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        for t in (self.t_day, self.t_quality, self.t_regime, self.t_model):
            tiles.addWidget(t, 1)
        self.reasons = QLabel("")
        self.reasons.setObjectName("muted")
        self.reasons.setWordWrap(True)
        # ranked case list: cards (top 20) or the full table
        self.view_mode = Segmented([("cards", "Cards"), ("table", "Table")], self._mode)
        lhead = QHBoxLayout()
        lhead.addWidget(section_label(f"Today's ranked case list — top {self.TOP_N}"))
        lhead.addStretch(1)
        lhead.addWidget(self.view_mode)
        self.cards = CardList()
        self.table, self.model, _ = make_table(CASE_COLUMNS, empty_text="No cases today.")
        self.table.setMinimumHeight(400)
        self.table.hide()
        self.empty = EmptyState("No daily cycle yet.", action="Run daily cycle", on_action=self.run_cycle,
                                icon="newspaper")
        self.empty.hide()
        self.network, self.network_text = _section("Top network clusters", "from public disclosures", Banner(DISCLAIMER, "warn"))
        self.forecast, self.forecast_text = _section("Top 25 forecast risks", "next 30 days", Banner(FORECAST_DISCLAIMER, "warn"))
        self.fingerprints, self.fingerprints_text = _section("Top fingerprint matches", "stocks that resemble a past confirmed case", Banner(DISCLAIMER, "warn"))
        self.note = InfoBanner(SYNTHETIC_NOTE + " Case priority is an interim transparent formula "
                           "(coverage-weighted daily percentile of the anomaly models + strongest detector score); "
                           "public-data cases are patterns, not proof.")
        layout = self.page()
        layout.addLayout(head)
        layout.addLayout(tiles)
        layout.addWidget(self.reasons)
        layout.addLayout(lhead)
        layout.addWidget(self.cards)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.empty)
        layout.addWidget(self.network)
        layout.addWidget(self.fingerprints)
        layout.addWidget(self.forecast)
        layout.addWidget(self.note)
        layout.addStretch(1)
        self.tables = [("Daily case list", self.table)]

    def _mode(self, mode: str) -> None:
        has = self.model.rowCount() > 0
        self.cards.setVisible(mode == "cards" and has)
        self.table.setVisible(mode == "table" and has)

    def refresh(self) -> None:
        self.run(_brief, self._loaded)
        self.run(_warm_start_needed, self.warm_btn.setVisible)

    def warm_start(self) -> None:
        self.warm_btn.setEnabled(False)
        self.reasons.setText("Learning from the stored trading days… this takes several minutes.")
        self.run(_warm_start, self._warmed)

    def _warmed(self, r: dict) -> None:
        self.warm_btn.setEnabled(True)
        self.refresh()
        self.reasons.setText(f"Warm start done: {r['days_learned']} days learned up to {r['last_day']}; "
                             f"{r['instruments_scored']:,} instruments can be scored.")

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

    def _set_cards(self, cases: list) -> None:
        self.cards.set_cards([CaseCard(i, c) for i, c in enumerate(cases[:self.TOP_N], 1)])

    def _loaded(self, b) -> None:
        if b and b.get("skipped"):
            return
        if not b:
            for t in (self.t_day, self.t_quality, self.t_regime, self.t_model):
                t.set("—", "", "no daily cycle has run yet")
            self.story.setText("No briefing yet.")
            self.reasons.setText("Run the daily cycle (or let the scheduler run it after NSE publishes the "
                                 "end-of-day files).")
            self.model.set_rows([])
            self._set_cards([])
            self.empty.show()
            self._mode(self.view_mode.current())
            return
        self.empty.hide()
        q = b["data_quality"]
        regime = b.get("drift", {}).get("regime", "—")
        d = b["decision"]
        decision = {"promoted": "challenger promoted", "rejected": "champion kept", "not_evaluable": "not evaluable"}.get(d, d.replace("_", " "))
        self.t_day.set(b["day"], "", f"generated {b['generated_at'][:16].replace('T', ' ')} UTC")
        stale = ", ".join((b.get("gate") or {}).get("stale_sources") or [])
        self.t_quality.set(q, "", f"old file received, fetched again later: {stale}" if stale else "L0 quality gate")
        self.t_regime.set(regime, "", b.get("drift", {}).get("calendar_key", ""))
        self.t_model.set(decision, "", "champion / challenger")
        why = ("; ".join(b["reasons"]) if b["reasons"] else "the challenger was not worse than the champion on "
               "any check.")
        self.story.setText(f"{b['day']}: market regime {regime}, data quality {q}, {decision}. "
                           f"{len(b['cases'])} cases on today's list.")
        self.reasons.setText("Why: " + why)
        from app.services.ai_service import breakdown_text
        cases = [{**c, "priority_from": breakdown_text(c.get("priority_breakdown") or {})} for c in b["cases"]]
        self._set_cards(cases)
        self.model.set_rows(_join(_join(cases, "detectors"), "top_features"))
        self._mode(self.view_mode.current())
        intel = b.get("intelligence") or {}
        matches = (intel.get("fingerprints") or {}).get("top") or []
        self.fingerprints_text.setText("\n".join(f"{i}. {m['symbol']} ({m['similarity']:.0%}): {m['reason']}" for i, m in enumerate(matches, 1)))
        self.fingerprints.setVisible(bool(matches))
        risk = intel.get("forecast") or {}
        self.forecast_text.setText("\n".join([risk.get("label", "")] + [f"{i}. {r['symbol']} ({r['risk_30d']:.3f}): {r['drivers']}" for i, r in enumerate(risk.get("top") or [], 1)]))
        self.forecast.setVisible(bool(risk.get("top")))
        clusters = (intel.get("network") or {}).get("top_clusters") or []
        self.network_text.setText("\n".join(f"{c['rank']}. {c['members']} entities share {', '.join(c['stock_names'][:6])} "
                                            f"({c['reason']}, score {c['score']:.2f})" for c in clusters))
        self.network.setVisible(bool(clusters))


class ModelLabView(BaseView):
    key = "modellab"

    def __init__(self, ctx, parent=None):
        import pyqtgraph as pg

        super().__init__(ctx, parent)
        refresh = QPushButton("↻ Refresh")
        refresh.clicked.connect(self.refresh)
        self.summary = QLabel("")
        self.summary.setObjectName("viewSubtitle")
        self.summary.setWordWrap(True)
        head = QHBoxLayout()
        head.addWidget(self.summary, 1)
        head.addWidget(refresh)
        legend = "<span style='color:{a}'>■</span>&nbsp;champion&nbsp;&nbsp;&nbsp;" \
                 "<span style='color:{b}'>■</span>&nbsp;challenger".format(a=theme.css("series.baseline"),
                                                                           b=theme.css("series.gold"))
        charts = QHBoxLayout()
        charts.setSpacing(16)
        self.plots = {}
        for key, title in (("recall", "Medium-strength recall@100 (SYNTHETIC)"),
                           ("false_alert", "Quiet-day false alerts")):
            frame, fl = card(title, ai=True)
            lab = QLabel(legend)
            lab.setObjectName("muted")
            fl.addWidget(lab)
            plot = pg.PlotWidget()
            theme.style_plot(plot)
            plot.setMenuEnabled(False)
            plot.setMouseEnabled(x=False, y=False)
            plot.hideButtons()
            plot.setMinimumHeight(180)
            fl.addWidget(plot, 1)
            charts.addWidget(frame, 1)
            self.plots[key] = plot
        self.plot = self.plots["recall"]
        self.table, self.model, _ = make_table(LAB_COLUMNS, empty_text="No daily cycles yet.")
        table_card, tl = card("Champion vs challenger, by day")
        tl.addWidget(self.table, 1)
        self.table.setMinimumHeight(200)
        layout = self.page()
        layout.addLayout(head)
        layout.addLayout(charts, 2)
        layout.addWidget(table_card, 2)
        layout.addWidget(InfoBanner(SYNTHETIC_NOTE))
        self.tables = [("Champion vs challenger", self.table)]

    def refresh(self) -> None:
        self.run(_lab, self._loaded)

    def _loaded(self, d: dict) -> None:
        import pyqtgraph as pg

        days = d["days"]
        promoted = sum(x["decision"] == "promoted" for x in days)
        cold = sum(x["decision"] == "promoted (cold start)" for x in days)
        pre_fix = sum(x["decision"].startswith("promoted (pre-fix") for x in days)
        self.summary.setText(f"{len(days)} daily cycle(s) shown: {promoted} promoted"
                             f"{f', {cold} promoted at cold start' if cold else ''}, {len(days) - promoted - cold - pre_fix} "
                             f"kept the champion{f', {pre_fix} pre-fix (not evaluable)' if pre_fix else ''}. Model versions: {d['model_versions']}."
                             + (f" Started from a PARTIAL replay (up to {d['adopted']['replay_last_day']})."
                                if (d.get("adopted") or {}).get("partial") else ""))
        self.model.set_rows([{**x, "reasons": "; ".join(x.get("reasons") or []) or "—"} for x in reversed(days)])
        nan = float("nan")
        x = list(range(len(days)))
        for name, plot in self.plots.items():
            plot.clear()
            for who, colour in (("champion", "series.baseline"), ("challenger", "series.gold")):
                key = f"{name}_{who}"
                y = [nan if v.get(key) is None else v[key] for v in days]
                plot.plot(x, y, pen=pg.mkPen(theme.color(colour), width=2), connect="finite")
