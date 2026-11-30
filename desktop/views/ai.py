"""
Nirikshak AI screens (build-prompt Phase 7): Review Queue, Near-miss sampler, SEBI Import, AI Knowledge,
Threshold Proposals, AI Health. Everything runs through app/services (ai_service, threshold_service,
verdict_service) in workers; nothing here decides anything.

Honesty rules: the AI number is the "estimated probability an analyst/SEBI would confirm", never a statement
that a crime occurred; metrics always carry their verdict count and window; "Trained on synthetic/demo
verdicts" is shown whenever any learned verdict came from a demo/synthetic alert.
"""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QSplitter, QVBoxLayout, QWidget,
)

from desktop.views.base import BaseView
from desktop.widgets.common import Banner, StatTile, make_table

AI_MEANING = ("AI = estimated probability an analyst/SEBI would confirm this alert, learned only from human/SEBI "
              "verdicts. Not a legal determination.")
DEMO_TEXT = "Trained on synthetic/demo verdicts ({d} of {n} learned verdicts) — not evidence of real-world performance."
LABELS = [("confirmed_manipulation", "1  Confirmed manipulation"), ("false_positive", "2  False positive"),
          ("inconclusive", "3  Inconclusive")]


def _ai():
    from app.services import ai_service
    return ai_service


def _ts():
    from app.services import threshold_service
    return threshold_service


def _vs():
    from app.services import verdict_service
    return verdict_service


def _title(text: str) -> QLabel:
    t = QLabel(text)
    t.setObjectName("viewTitle")
    return t


def _note(text: str) -> QLabel:
    n = QLabel(text)
    n.setWordWrap(True)
    return n


class _AiView(BaseView):
    """Shared bits: a demo banner, confirm/choose-file hooks (tests replace them), the reviewer name."""

    def _demo_banner(self) -> Banner:
        b = Banner("", "warn")
        b.hide()
        return b

    def _show_demo(self, banner: Banner, learned: int, demo: int) -> None:
        banner.setText(DEMO_TEXT.format(d=demo, n=learned))
        banner.setVisible(demo > 0)

    def confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.Yes

    def choose_open(self, caption: str, filt: str) -> str:
        return QFileDialog.getOpenFileName(self, caption, "", filt)[0]

    def choose_save(self, caption: str, name: str, filt: str) -> str:
        return QFileDialog.getSaveFileName(self, caption, name, filt)[0]

    @property
    def reviewer(self) -> str:
        return (self.ctx.settings.reviewer_name or "").strip()

    def _verdict_buttons(self, slot) -> tuple:
        row = QHBoxLayout()
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Notes (optional)")
        row.addWidget(self.notes, 1)
        buttons = {}
        for label, text in LABELS:
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, lab=label: slot(lab))
            row.addWidget(b)
            buttons[label] = b
        return row, buttons

    def _shortcuts(self, widget, slot) -> None:
        for i, (label, _) in enumerate(LABELS, start=1):
            QShortcut(QKeySequence(str(i)), widget, activated=lambda lab=label: slot(lab),
                      context=Qt.WidgetWithChildrenShortcut)


# -- 1. Review Queue ---------------------------------------------------------------------------------------
QUEUE_COLUMNS = [
    ("symbol", "Scrip", "text"), ("pattern_type", "Pattern", "text"), ("severity", "Severity", "severity"),
    ("score", "Rule Score", "float3"), ("ai", "AI (est. probability analyst/SEBI would confirm)", "text"),
    ("case_priority", "Case priority", "float3"), ("breakdown", "Priority from", "text"),
    ("event_date", "Event date", "text"), ("source", "Source", "text"),
]


class ReviewQueueView(_AiView):
    key = "review"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.selected = None
        self.reviewed = 0
        self.banner = self._demo_banner()
        self.order = QComboBox()
        self.order.addItem("Most uncertain first (best for teaching the AI)", "uncertain")
        self.order.addItem("Most urgent first (case priority)", "urgent")
        self.order.setToolTip("Uncertain: AI probability closest to 50 % first (untrained patterns count as fully "
                              "uncertain), then case priority. Urgent: case priority first (detector, anomaly, AI "
                              "and weak-label heads, persistence — breakdown shown).")
        self.order.currentIndexChanged.connect(lambda _: self.refresh())
        self.source = QComboBox()
        self.source.addItem("All sources", None)
        self.source.setToolTip("eod_daily = the day's Daily Case List (top 20) promoted to alerts; live_fyers / "
                               "eod_history = watchlist scans; synthetic_demo = sample data.")
        self.source.currentIndexChanged.connect(lambda _: self.refresh())
        self.info = _note("Open alerts without a verdict. " + AI_MEANING + " Keys 1 / 2 / 3 write a verdict.")
        self.counts = QLabel("")
        self.table, self.model, self.proxy = make_table(QUEUE_COLUMNS)
        self.table.setSortingEnabled(False)            # keep the uncertainty order
        self.tables = [("review_queue", self.table)]
        self.table.selectionModel().selectionChanged.connect(self._selected)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        buttons, self.buttons = self._verdict_buttons(self.write_verdict)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.addWidget(self.detail, 1)
        rv.addLayout(buttons)
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        lay = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(_title("Review Queue"))
        head.addStretch(1)
        head.addWidget(QLabel("Source"))
        head.addWidget(self.source)
        head.addWidget(QLabel("Order"))
        head.addWidget(self.order)
        lay.addLayout(head)
        lay.addWidget(self.banner)
        lay.addWidget(self.info)
        lay.addWidget(self.counts)
        lay.addWidget(split, 1)
        self._shortcuts(self, self.write_verdict)

    def refresh(self) -> None:
        self.load(_ai().review_queue, order=self.order.currentData(), source=self.source.currentData(),
                  on_result=self._show)

    def _show(self, q: dict) -> None:
        current = self.source.currentData()
        self.source.blockSignals(True)
        self.source.clear()
        self.source.addItem("All sources", None)
        for s in sorted(set(q["sources"]) | ({current} if current else set())):
            self.source.addItem(s, s)
        self.source.setCurrentIndex(max(0, self.source.findData(current)))
        self.source.blockSignals(False)
        self.model.set_rows(q["rows"])
        self._show_demo(self.banner, q["learned"], q["learned_demo"])
        frozen = " Knowledge base FROZEN: verdicts are recorded but not learned." if q["frozen"] else ""
        fw = q["fusion"]
        how = "learned from verdicts" if fw["learned"] else "fixed formula"
        weights = ", ".join(f"{k} {v:.2f}" for k, v in fw["weights"].items() if v > 0)
        self.counts.setText(f"{q['total']} alerts to review · AI learned from {q['learned']} verdicts · "
                            f"KB v{q['kb_version']} · case-priority weights ({how}): {weights}.{frozen}")
        if q["rows"]:
            self.table.selectRow(0)
        else:
            self.selected = None
            self.detail.setPlainText("Nothing to review.")

    def _selected(self, *_):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        row = self.proxy.source_row(rows[0].row())
        self.selected = row["id"]
        self.load(_ai().review_detail, row["id"], on_result=self._detail)

    def _detail(self, d: dict) -> None:
        if d["alert_id"] != self.selected:
            return
        a = d["assessment"]
        br = a.get("priority_breakdown") or {}
        tot = sum(br.values()) or 1.0
        lines = [f"Rule Score: {d['score']:.3f} ({d['severity']}) — not a manipulation probability.",
                 f"Case priority {a['case_priority']:.3f}: " + ", ".join(
                     f"{k} {v / tot:.0%}" for k, v in sorted(br.items(), key=lambda kv: -kv[1])), "",
                 "Detector explanation:", d["explanation"], "", "AI assessment:", a["explanation"], ""]
        if a["top_features"]:
            lines.append("Top features (contribution to the AI estimate):")
            lines += [f"  {f['name']}: {f['contribution']:+.3f}"
                      + (f" (value {f['value']:.3g})" if f["value"] is not None else "") for f in a["top_features"]]
            lines.append("")
        sim = a["similar_cases"]
        lines.append("Similar past cases: " + sim["reason"])
        lines += [f"  {c['label']} · similarity {c['similarity']:.2f} · alert {c['alert_id'][:8]}" for c in sim["cases"]]
        if a.get("weak_probability") is not None:
            lines += ["", f"Weak-label head (exchange lists / price-band cuts, not verdicts): {a['weak_probability']:.0%}"]
        self.detail.setPlainText("\n".join(lines))

    def write_verdict(self, label: str) -> None:
        if not self.selected:
            return
        alert_id, notes = self.selected, self.notes.text().strip()
        self.notes.clear()
        self.load(_ai().submit_review, alert_id, label, self.reviewer, notes, on_result=self._written)

    def _written(self, _res) -> None:
        self.reviewed += 1
        self.refresh()


# -- 2. Near-miss sampler ----------------------------------------------------------------------------------
NM_COLUMNS = [
    ("symbol", "Scrip", "text"), ("pattern_type", "Detector", "text"), ("threshold_name", "Threshold", "text"),
    ("value", "Value", "float3"), ("threshold_value", "Threshold value", "float3"),
    ("share_of_threshold", "Share of threshold", "float3"), ("segment", "Segment", "text"),
    ("event_date", "Event date", "text"), ("source", "Source", "text"),
]


class NearMissView(_AiView):
    key = "nearmiss"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.info = _note("Near-misses: checks whose key value reached at least 70 % of the threshold but did not "
                          "fire — from the live scan, the end-of-day public-data detectors (source eod) and the "
                          "derivative detectors. They are NOT alerts. Reviewing a random sample is the only way to learn that a "
                          "threshold is too strict; reviews feed threshold proposals, not the AI estimate.")
        self.sample_btn = QPushButton("New random sample")
        self.sample_btn.clicked.connect(self.refresh)
        self.table, self.model, self.proxy = make_table(NM_COLUMNS)
        self.tables = [("near_misses", self.table)]
        buttons, self.buttons = self._verdict_buttons(self.review)
        head = QHBoxLayout()
        head.addWidget(_title("Near-miss sampler"))
        head.addStretch(1)
        head.addWidget(self.sample_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(head)
        lay.addWidget(self.info)
        lay.addWidget(self.table, 1)
        lay.addLayout(buttons)
        self._shortcuts(self, self.review)

    def refresh(self) -> None:
        self.load(_ts().sample_rows, 20, on_result=self.model.set_rows)

    def review(self, label: str) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        cid = self.proxy.source_row(rows[0].row())["id"]
        notes = self.notes.text().strip()
        self.notes.clear()
        self.load(_ts().review_candidate, cid, label, self.reviewer, notes, on_result=lambda _: self.refresh())


# -- 3. SEBI import ----------------------------------------------------------------------------------------
MATCH_COLUMNS = [("order_ref", "Order", "text"), ("alert_id", "Alert", "text"), ("event_date", "Event date", "text"),
                 ("label", "Verdict", "text")]
UNMATCHED_COLUMNS = [("order_ref", "Order", "text"), ("symbol", "Scrip", "text"),
                     ("pattern_type", "Pattern", "text"), ("period_start", "From", "text"),
                     ("period_end", "To", "text"), ("reason", "Why not matched", "text")]


class SebiImportView(_AiView):
    key = "sebi"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.path = None
        self.pick_btn = QPushButton("Choose CSV…")
        self.pick_btn.clicked.connect(self.pick)
        self.confirm_btn = QPushButton("Import matched verdicts")
        self.confirm_btn.setEnabled(False)
        self.confirm_btn.clicked.connect(self.do_import)
        self.info = _note("CSV columns: order_ref, order_date, order_url, order_type (final|interim), symbol, "
                          "exchange, period_start, period_end, pattern_type, outcome (confirmed|dismissed). Each "
                          "row matches alerts of that scrip and pattern in the period; unmatched rows are listed, "
                          "never invented. SEBI verdicts override analyst verdicts.")
        self.result = QLabel("")
        self.matched, self.m_model, _ = make_table(MATCH_COLUMNS)
        self.unmatched, self.u_model, _ = make_table(UNMATCHED_COLUMNS)
        self.tables = [("sebi_matched", self.matched), ("sebi_unmatched", self.unmatched)]
        head = QHBoxLayout()
        head.addWidget(_title("SEBI Import"))
        head.addStretch(1)
        head.addWidget(self.pick_btn)
        head.addWidget(self.confirm_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(head)
        lay.addWidget(self.info)
        lay.addWidget(self.result)
        lay.addWidget(QLabel("Matches (preview)"))
        lay.addWidget(self.matched, 2)
        lay.addWidget(QLabel("Unmatched rows"))
        lay.addWidget(self.unmatched, 1)

    def pick(self) -> None:
        path = self.choose_open("SEBI order CSV", "CSV (*.csv)")
        if path:
            self.path = path
            self.load(_vs().import_sebi_orders, path, dry_run=True, on_result=self._preview)

    def _preview(self, res: dict) -> None:
        self.m_model.set_rows(res["matched"])
        self.u_model.set_rows(res["unmatched"])
        verb = "would be written" if res["dry_run"] else "written"
        self.result.setText(f"{len(res['matched'])} verdict(s) {verb}; {len(res['unmatched'])} row(s) unmatched.")
        self.confirm_btn.setEnabled(res["dry_run"] and bool(res["matched"]))

    def do_import(self) -> None:
        if self.path and self.confirm("Import SEBI verdicts",
                                      "Write the matched SEBI verdicts? Verdicts are permanent (append-only)."):
            self.load(_vs().import_sebi_orders, self.path, dry_run=False, on_result=self._preview)


# -- 4. AI Knowledge ---------------------------------------------------------------------------------------
KB_COLUMNS = [("version", "Version", "int"), ("created_at", "When (UTC)", "text"), ("event_type", "Event", "text"),
              ("actor", "By", "text"), ("summary", "What", "text"), ("evidence_n", "Evidence (verdicts)", "int")]
EVENT_TYPES = ["", "verdict_learned", "weak_label_learned", "threshold_proposed", "threshold_applied",
               "threshold_rejected", "drift_detected", "rollback", "freeze", "unfreeze"]


class AiKnowledgeView(_AiView):
    key = "aiknowledge"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.filter = QComboBox()
        self.filter.addItems([t or "all events" for t in EVENT_TYPES])
        self.filter.currentIndexChanged.connect(lambda _: self.refresh())
        self.state = QLabel("")
        self.table, self.model, self.proxy = make_table(KB_COLUMNS)
        self.tables = [("kb_versions", self.table)]
        self.v1, self.v2 = QSpinBox(), QSpinBox()
        for s in (self.v1, self.v2):
            s.setRange(0, 10 ** 9)
        self.diff_btn = QPushButton("Diff")
        self.diff_btn.clicked.connect(self.diff)
        self.diff_text = QPlainTextEdit()
        self.diff_text.setReadOnly(True)
        self.rollback_btn = QPushButton("Roll back to selected version…")
        self.rollback_btn.clicked.connect(self.rollback)
        self.freeze_btn = QPushButton("Freeze…")
        self.freeze_btn.clicked.connect(lambda: self.set_frozen(True))
        self.unfreeze_btn = QPushButton("Unfreeze…")
        self.unfreeze_btn.clicked.connect(lambda: self.set_frozen(False))
        self.export_btn = QPushButton("Export…")
        self.export_btn.clicked.connect(self.export)
        head = QHBoxLayout()
        head.addWidget(_title("AI Knowledge"))
        head.addStretch(1)
        head.addWidget(QLabel("Show"))
        head.addWidget(self.filter)
        actions = QHBoxLayout()
        for b in (self.rollback_btn, self.freeze_btn, self.unfreeze_btn, self.export_btn):
            actions.addWidget(b)
        actions.addStretch(1)
        diffrow = QHBoxLayout()
        diffrow.addWidget(QLabel("Diff version"))
        diffrow.addWidget(self.v1)
        diffrow.addWidget(QLabel("against"))
        diffrow.addWidget(self.v2)
        diffrow.addWidget(self.diff_btn)
        diffrow.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(head)
        lay.addWidget(_note("Every change to the AI's knowledge is a numbered, permanent event. Rollback writes a "
                            "new event and keeps history; frozen = verdicts are recorded but nothing is learned and "
                            "no threshold changes."))
        lay.addWidget(self.state)
        lay.addLayout(actions)
        lay.addWidget(self.table, 2)
        lay.addLayout(diffrow)
        lay.addWidget(self.diff_text, 1)

    def refresh(self) -> None:
        et = EVENT_TYPES[self.filter.currentIndex()] or None
        self.load(_ai().kb_timeline, et, on_result=self.model.set_rows)
        self.load(_ai().status, on_result=self._state)

    def _state(self, st: dict) -> None:
        fz = st["frozen"]
        frozen = ", ".join(k for k, v in fz.items() if v) or "no"
        self.state.setText(f"KB v{st['kb_version']} · learned from {st['learned']} verdicts · frozen: {frozen}")
        self.v2.setValue(st["kb_version"])

    def _selected_version(self):
        rows = self.table.selectionModel().selectedRows()
        return self.proxy.source_row(rows[0].row())["version"] if rows else None

    def diff(self) -> None:
        self.load(_ai().diff, self.v1.value(), self.v2.value(),
                  on_result=lambda d: self.diff_text.setPlainText(json.dumps(d, indent=1, default=str)[:200_000]))

    def rollback(self) -> None:
        v = self._selected_version()
        if v is None:
            return
        if self.confirm("Roll back", f"Restore the AI knowledge (learners and thresholds) to version {v}? "
                                     "A rollback event is written; history is kept."):
            self.load(_ai().rollback, v, self.reviewer or "desktop analyst", reason="manual rollback from the desktop",
                      on_result=lambda _: self.refresh())

    def set_frozen(self, frozen: bool) -> None:
        verb = "Freeze" if frozen else "Unfreeze"
        text = ("Freeze the AI? Verdicts are still recorded, but nothing is learned and no threshold changes."
                if frozen else "Unfreeze the AI? Verdicts recorded while frozen are learned now.")
        if self.confirm(verb, text):
            fn = _ai().freeze if frozen else _ai().unfreeze
            self.load(fn, self.reviewer or "desktop analyst", on_result=lambda _: self.refresh())

    def export(self) -> None:
        path = self.choose_save("Export AI knowledge (audit)", "nirikshak_ai_kb.json", "JSON (*.json)")
        if path and self.confirm("Export", f"Write the verdict log, KB events and current state to {path}?"):
            self.load(_ai().export_kb, path, on_result=lambda r: self.state.setText(
                f"Exported {r['verdicts']} verdicts and {r['kb_versions']} KB events to {r['path']}"))


# -- 5. Threshold proposals --------------------------------------------------------------------------------
PROPOSAL_COLUMNS = [
    ("version", "Proposal (KB v)", "int"), ("threshold_name", "Threshold", "text"), ("segment", "Segment", "text"),
    ("old", "Current", "float3"), ("new", "Proposed", "float3"), ("direction", "Change", "text"),
    ("reviewed_alerts", "Reviewed alerts", "int"), ("confirmed", "Confirmed", "int"),
    ("false_positive", "False positive", "int"), ("precision_upper_90", "Precision 90 % upper bound", "float3"),
    ("near_miss_confirmed", "Confirmed near-misses", "int"), ("reason", "Why", "text"),
]
OVERVIEW_COLUMNS = [("threshold_name", "Threshold", "text"), ("pattern_type", "Detector", "text"),
                    ("segment", "Segment", "text"), ("value", "Value", "float3"), ("limits", "Limits", "text"),
                    ("basis", "Basis", "text")]


class ThresholdProposalsView(_AiView):
    key = "thresholds"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.table, self.model, self.proxy = make_table(PROPOSAL_COLUMNS)
        self.overview, self.o_model, _ = make_table(OVERVIEW_COLUMNS)
        self.tables = [("threshold_proposals", self.table), ("thresholds_adapted", self.overview)]
        self.approve_btn = QPushButton("Approve…")
        self.approve_btn.clicked.connect(self.approve)
        self.reject_btn = QPushButton("Reject…")
        self.reject_btn.clicked.connect(self.reject)
        head = QHBoxLayout()
        head.addWidget(_title("Threshold Proposals"))
        head.addStretch(1)
        head.addWidget(self.approve_btn)
        head.addWidget(self.reject_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(head)
        lay.addWidget(_note("Proposals come from reviewed alerts (precision posterior) and reviewed near-misses, per "
                            "segment (liquidity bucket | instrument type), at most 10 % per change, within fixed "
                            "limits, at most once per 7 days, never with fewer than 20 reviewed samples. Nothing "
                            "changes in the scans until a proposal is approved. Every adapted value is still an "
                            "UNVALIDATED_HEURISTIC."))
        lay.addWidget(self.table, 1)
        lay.addWidget(QLabel("Current values: base and adapted"))
        lay.addWidget(self.overview, 1)

    def refresh(self) -> None:
        self.load(_ts().pending_rows, on_result=self.model.set_rows)
        self.load(_ts().overview_rows, on_result=self.o_model.set_rows)

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.proxy.source_row(rows[0].row()) if rows else None

    def approve(self) -> None:
        p = self._selected()
        if p and self.confirm("Approve threshold change",
                              f"Change {p['threshold_name']} for {p['segment']} from {p['old']:.4g} to "
                              f"{p['new']:.4g}? Live scans in this segment use the new value from the next scan."):
            self.load(_ts().approve, p["version"], self.reviewer or "desktop analyst", on_result=lambda _: self.refresh())

    def reject(self) -> None:
        p = self._selected()
        if p and self.confirm("Reject proposal", f"Reject the proposal for {p['threshold_name']} ({p['segment']})?"):
            self.load(_ts().reject, p["version"], self.reviewer or "desktop analyst", "rejected in the desktop",
                      on_result=lambda _: self.refresh())


# -- 6. AI Health ------------------------------------------------------------------------------------------
HEALTH_COLUMNS = [
    ("pattern", "Pattern", "text"), ("verdicts", "Verdicts", "int"), ("confirmed", "Confirmed", "int"),
    ("false_positive", "False positive", "int"), ("active", "Model", "text"), ("weights", "Ensemble weights", "text"),
    ("window", "Metric window (verdicts)", "int"), ("log_loss", "Log-loss", "float3"), ("brier", "Brier", "float3"),
    ("precision", "Precision at 0.5", "float3"), ("ece", "Calibration error (ECE)", "float3"),
    ("drift", "Drift", "text"),
]


class AiHealthView(_AiView):
    key = "aihealth"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        import pyqtgraph as pg
        self.banner = self._demo_banner()
        self.alarm = Banner("", "warn")
        self.alarm.hide()
        self.t_verdicts, self.t_learned = StatTile("Verdicts recorded"), StatTile("Learned")
        self.t_kb, self.t_frozen = StatTile("KB version"), StatTile("Frozen")
        tiles = QHBoxLayout()
        for t in (self.t_verdicts, self.t_learned, self.t_kb, self.t_frozen):
            tiles.addWidget(t)
        self.table, self.model, self.proxy = make_table(HEALTH_COLUMNS)
        self.tables = [("ai_health", self.table)]
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._plot())
        self.plot = pg.PlotWidget(background="#14171c")
        self.plot.setLabel("bottom", "predicted probability (bin mean)")
        self.plot.setLabel("left", "share confirmed")
        self._fix_axes()
        self.curve_note = QLabel("")
        self.fusion_note = _note("")
        self._status = None
        lay = QVBoxLayout(self)
        lay.addWidget(_title("AI Health"))
        lay.addWidget(self.banner)
        lay.addWidget(self.alarm)
        lay.addLayout(tiles)
        lay.addWidget(_note("Prequential metrics: each verdict is predicted before the model learns from it. "
                            "Metrics are over the last N verdicts of each pattern (N shown). " + AI_MEANING))
        lay.addWidget(self.table, 1)
        lay.addWidget(self.fusion_note)
        lay.addWidget(self.curve_note)
        lay.addWidget(self.plot, 1)

    def refresh(self) -> None:
        self.load(_ai().status, on_result=self._show)

    def _show(self, st: dict) -> None:
        self._status = st
        self._show_demo(self.banner, st["learned"], st["learned_demo"])
        self.t_verdicts.set(st["verdicts_recorded"])
        self.t_learned.set(st["learned"], f"{st['weak_labels']} weak labels (separate head)")
        self.t_kb.set(st["kb_version"])
        fz = [k for k, v in st["frozen"].items() if v]
        self.t_frozen.set(", ".join(fz) or "no")
        alarms = []
        if st.get("safety_rollback"):
            alarms.append(f"Automatic safety rollback at KB v{st['safety_rollback']['version']}: "
                          f"{st['safety_rollback'].get('reason', '')}")
        drifting = [p for p, d in st["patterns"].items() if d["drift"] and d["drift"]["boost_left"] > 0]
        if drifting:
            alarms.append("Drift detected recently for: " + ", ".join(drifting) + " (models re-adapting).")
        self.alarm.setText(" ".join(alarms))
        self.alarm.setVisible(bool(alarms))
        fw = st["fusion"]
        self.fusion_note.setText(
            "Case-priority weights (" + ("learned from verdicts to maximise precision@%d over %d reviewed cases"
                                         % (fw["k"], fw["cases"]) if fw["learned"] else
                                         "fixed formula until 30 reviewed cases with 8 of each outcome") + "): "
            + ", ".join(f"{k} {v:.2f}" for k, v in fw["weights"].items()))
        cs = st["cold_start"]
        rows = []
        for p, d in sorted(st["patterns"].items()):
            r = d["rolling"]
            rows.append({"pattern": p, "verdicts": d["verdicts"], "confirmed": d["confirmed"],
                         "false_positive": d["false_positive"],
                         "active": "active" if d["active"] else
                         f"not yet trained ({d['verdicts']}/{cs['min_verdicts']}, ≥ {cs['min_per_class']} each)",
                         "weights": ", ".join(f"{k} {v:.2f}" for k, v in d["ensemble_weights"].items()),
                         "window": r["n"], "log_loss": r["log_loss"], "brier": r["brier"],
                         "precision": r["precision_at_0_5"], "ece": r["ece"],
                         "drift": f"{d['drift']['events']} event(s)" if d["drift"] and d["drift"]["events"] else "—"})
        self.model.set_rows(rows)
        if rows:
            self.table.selectRow(0)
        self._plot()

    def _fix_axes(self) -> None:
        """Probability vs share confirmed: both axes always exactly 0–1 (no auto-range, no panning out)."""
        item = self.plot.getPlotItem()
        item.disableAutoRange()
        item.setLimits(xMin=0, xMax=1, yMin=0, yMax=1)
        item.setXRange(0, 1, padding=0)
        item.setYRange(0, 1, padding=0)

    def _plot(self) -> None:
        import pyqtgraph as pg
        self.plot.clear()
        st = self._status
        sel = self.table.selectionModel().selectedRows() if st else []
        if not st or not sel:
            self.curve_note.setText("Calibration curve: select a pattern.")
            return
        p = self.proxy.source_row(sel[0].row())["pattern"]
        curve = st["patterns"][p]["calibration_curve"]
        n = sum(b["n"] for b in curve)
        self.curve_note.setText(f"Calibration curve for {p} (all {n} verdicts; dashed = perfect calibration).")
        self.plot.plot([0, 1], [0, 1], pen=pg.mkPen("#6e7681", style=Qt.PenStyle.DashLine))
        if curve:
            self.plot.plot([b["mean_p"] for b in curve], [b["frac_pos"] for b in curve], pen=pg.mkPen("#4f9cf9", width=2),
                           symbol="o", symbolSize=6)
        self._fix_axes()


# -- Phase H: emerging patterns ----------------------------------------------------------------------------
EMERGING_COLUMNS = [("id", "Cluster", "int"), ("status", "Status", "text"), ("name", "Name", "text"),
                    ("weeks", "Weeks seen", "int"), ("members", "Members", "int"), ("first_week", "First week", "text"),
                    ("profile_text", "Common residual profile (peer z)", "text")]


def _platform():
    from app.platform.profile import get_platform
    return get_platform()


def _emerging_rows():
    from app.services import emerging_service
    return emerging_service.rows(_platform())


def _promote(db, cid, name, actor):
    from app.services import emerging_service
    return emerging_service.promote(_platform(), db, cid, name, actor)


def _dismiss(db, cid, actor):
    from app.services import emerging_service
    return emerging_service.dismiss(_platform(), db, cid, actor)


class EmergingPatternsView(_AiView):
    key = "emerging"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.table, self.model, self.proxy = make_table(EMERGING_COLUMNS)
        self.tables = [("emerging_patterns", self.table)]
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._members())
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name for the new pattern")
        self.promote_btn = QPushButton("Name and promote…")
        self.promote_btn.clicked.connect(self.promote)
        self.dismiss_btn = QPushButton("Dismiss…")
        self.dismiss_btn.clicked.connect(self.dismiss)
        self.members = QPlainTextEdit()
        self.members.setReadOnly(True)
        head = QHBoxLayout()
        head.addWidget(_title("Emerging Patterns"))
        head.addStretch(1)
        head.addWidget(self.name)
        head.addWidget(self.promote_btn)
        head.addWidget(self.dismiss_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(head)
        lay.addWidget(_note("Each week, instrument-days with a high L3 anomaly that no rule detector explains are "
                            "clustered by their peer-residual profile. A cluster seen in at least 3 weeks with at least "
                            "5 members becomes a candidate. Nothing is named or promoted automatically: a promoted "
                            "pattern gets its own verdict learner, and its later matches in the daily cycle become "
                            "alerts to review. A similar profile is NOT a finding of manipulation."))
        lay.addWidget(self.table, 2)
        lay.addWidget(QLabel("Recent members"))
        lay.addWidget(self.members, 1)

    def refresh(self) -> None:
        self.run(_emerging_rows, self._show)

    def _show(self, rows: list) -> None:
        for r in rows:
            r["profile_text"] = ", ".join(f"{k.replace('_pz', '')} {v:+.1f}" for k, v in r["profile"].items()
                                          if v is not None)
        self.model.set_rows(rows)

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.proxy.source_row(rows[0].row()) if rows else None

    def _members(self) -> None:
        r = self._selected()
        self.members.setPlainText("\n".join(f"{d}  {s}" for d, s in r["recent_members"]) if r else "")

    def promote(self) -> None:
        r, name = self._selected(), self.name.text().strip()
        if r and name and self.confirm("Promote pattern", f"Promote cluster {r['id']} as '{name}'? Its matches "
                                                          "in the daily cycle will become alerts to review."):
            self.load(_promote, r["id"], name, self.reviewer or "desktop analyst", on_result=lambda _: self.refresh())

    def dismiss(self) -> None:
        r = self._selected()
        if r and self.confirm("Dismiss cluster", f"Dismiss cluster {r['id']}? It is kept so the same profile "
                                                 "doesn't come back as new."):
            self.load(_dismiss, r["id"], self.reviewer or "desktop analyst", on_result=lambda _: self.refresh())
