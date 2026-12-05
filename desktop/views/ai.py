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

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QSpinBox, QSplitter, QVBoxLayout, QWidget,
)

from desktop import theme
from desktop.views.base import BaseView
from desktop.views.sebi_review import OrderReview
from desktop.widgets.common import Banner, make_table
from desktop.widgets.components import (
    CardList, EmptyState, InfoBanner, KpiTile, ProfileBars, card, pill, titled_card,
)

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

    def ask_open_settings(self) -> bool:
        box = QMessageBox(QMessageBox.Information, "Reviewer name", "Set your reviewer name to record verdicts", parent=self)
        settings = box.addButton("Open Settings", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        return box.clickedButton() is settings

    def has_reviewer(self) -> bool:
        """Verdicts need a name: without one, offer the Settings field. True when there is a name in the end."""
        if not self.reviewer and self.ask_open_settings():
            self.ctx.open_settings(reviewer=True)
        return bool(self.reviewer)

    def _verdict_buttons(self, slot) -> tuple:
        row = QHBoxLayout()
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Notes (optional)")
        row.addWidget(self.notes, 1)
        buttons = {}
        for label, text in LABELS:
            b = QPushButton(text)
            b.setObjectName("verdict")
            b.setProperty("kind", {"confirmed_manipulation": "confirmed"}.get(label, label))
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
    ("ai", "AI (est. probability analyst/SEBI would confirm)", "text"), ("case_priority", "Priority", "float3"),
    ("score", "Rule Score", "float3"), ("event_date", "Event date", "text"), ("source", "Source", "text"),
    ("breakdown", "Priority from", "text"),
]


CONTEXT_DELAY_MS = 400


def _reviewed_today(db) -> int:
    """Verdicts written today (IST)."""
    from datetime import datetime
    import pytz
    from app.db.models import Verdict
    ist = pytz.timezone("Asia/Kolkata")
    today = datetime.now(ist).date()
    return sum(1 for (t,) in db.query(Verdict.created_at).all()
               if t and t.replace(tzinfo=pytz.utc).astimezone(ist).date() == today)


def _review_case(db, alert_id: str) -> dict:
    from app.services import alerts_service
    return alerts_service.get_alert(db, alert_id).model_dump(mode="json")


class ReviewQueueView(_AiView):
    """
    Focus mode (NIRIKSHAK_UI_REDESIGN.md §7.3): one case at a time on the investigation page, big verdict buttons
    (1 / 2 / 3), J/K next/previous, N notes, S skip; a gold toast with the pattern's AI progress after each verdict.
    """
    key = "review"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        from desktop.views.investigation import InvestigationPanel
        from desktop.widgets.components import EmptyState, Segmented, progress_bar
        self.selected = None
        self.reviewed = 0
        self.crumb = ""
        self._order = "uncertain"
        self.banner = self._demo_banner()
        # header: progress · ordering · source · list toggle
        self.progress_label = QLabel("Today: — reviewed")
        self.progress = progress_bar(0, 20, height=6)
        self.progress.setFixedWidth(220)
        self.order = Segmented([("uncertain", "Most uncertain first"), ("urgent", "Most urgent first")],
                               self._set_order)
        self.order.setToolTip("Most uncertain first (best for teaching the AI): AI probability closest to 50 % "
                              "first (untrained patterns count as fully uncertain), then case priority. Most urgent "
                              "first: case priority (detector, anomaly, AI and weak-label heads, persistence).")
        self.source = QComboBox()
        self.source.addItem("All sources", None)
        self.source.setToolTip("eod_daily = the day's Daily Case List (top 20) promoted to alerts; live_fyers / "
                               "live_upstox (by the provider that served the data) / eod_history = watchlist scans; synthetic_demo = sample data.")
        self.source.currentIndexChanged.connect(lambda _: self.refresh())
        self.list_toggle = QPushButton("Cases ◂")
        self.list_toggle.setCheckable(True)
        self.list_toggle.setChecked(True)
        self.list_toggle.setToolTip("Show / hide the list of remaining cases")
        head = QHBoxLayout()
        head.setSpacing(12)
        head.addWidget(self.progress_label)
        head.addWidget(self.progress)
        head.addStretch(1)
        head.addWidget(self.order)
        head.addWidget(self.source)
        head.addWidget(self.list_toggle)
        self.info = _note("Open alerts without a verdict. " + AI_MEANING + " Keys 1 / 2 / 3 write a verdict.")
        self.info.setObjectName("muted")
        self.counts = QLabel("")
        self.counts.setObjectName("muted")
        self.counts.setWordWrap(True)
        # left: compact list of the remaining cases
        self.table, self.model, self.proxy = make_table(QUEUE_COLUMNS, empty_text="Queue empty.")
        self.table.setSortingEnabled(False)            # keep the queue order
        self.tables = [("review_queue", self.table)]
        self.table.selectionModel().selectionChanged.connect(self._selected)
        for c in range(3, len(QUEUE_COLUMNS)):        # compact list: scrip, pattern, severity
            self.table.setColumnHidden(c, True)
        self.list_toggle.toggled.connect(lambda on: (self.table.setVisible(on),
                                                     self.list_toggle.setText("Cases ◂" if on else "Cases ▸")))
        # verdict bar
        bar = QFrame()
        bar.setObjectName("card")
        bl = QVBoxLayout(bar)
        bl.setContentsMargins(12, 10, 12, 10)
        bl.setSpacing(8)
        row = QHBoxLayout()
        self.buttons = {}
        for label, text in LABELS:
            b = QPushButton(text)
            b.setObjectName("verdict")
            b.setProperty("kind", {"confirmed_manipulation": "confirmed"}.get(label, label))
            b.clicked.connect(lambda _=False, lab=label: self.write_verdict(lab))
            row.addWidget(b, 1)
            self.buttons[label] = b
        self.notes = QLineEdit()
        self.notes.setPlaceholderText("Notes (optional) — N to focus")
        hints = QLabel("J / K next / previous · S skip · every verdict teaches the AI")
        hints.setObjectName("muted")
        hints.setWordWrap(True)
        nrow = QHBoxLayout()
        nrow.addWidget(self.notes, 1)
        nrow.addWidget(hints)
        bl.addLayout(row)
        bl.addLayout(nrow)
        self.detail = InvestigationPanel(self, bar)
        self.detail.context_card.show()
        self.empty = EmptyState("", action="Open AI Health", on_action=lambda: self.ctx.go_to("aihealth"),
                                icon="circle-check", ai=True)
        self.empty.hide()
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 7)
        split.setSizes([420, 1100])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 14, 24, 12)
        lay.setSpacing(10)
        lay.addLayout(head)
        lay.addWidget(self.banner)
        lay.addWidget(self.counts)
        lay.addWidget(split, 1)
        lay.addWidget(self.empty, 1)
        self.split = split
        self._list_auto = True
        self._shortcuts(self, self.write_verdict)
        for key, fn in (("J", lambda: self._step(1)), ("K", lambda: self._step(-1)), ("S", lambda: self._step(1)),
                        ("N", self.notes.setFocus)):
            QShortcut(QKeySequence(key), self, activated=fn, context=Qt.WidgetWithChildrenShortcut)

    def showEvent(self, e) -> None:
        if self._list_auto:                      # first show only: narrow windows start with the case list collapsed
            self._list_auto = False
            self.list_toggle.setChecked(self.window().width() >= 1500)
        super().showEvent(e)

    def _set_order(self, order: str) -> None:
        self._order = order
        self.refresh()

    def refresh(self) -> None:
        self.load(_ai().review_queue, order=self._order, source=self.source.currentData(), on_result=self._show)
        self.load(_reviewed_today, on_result=self._today)

    def _today(self, n: int) -> None:
        target = int(getattr(self.ctx.settings, "review_target", 20) or 20)
        self._reviewed_today = n
        self.progress_label.setText(f"Today: {n} of {target} reviewed")
        self.progress.setRange(0, target)
        self.progress.setValue(min(n, target))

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
        has = bool(q["rows"])
        self.split.setVisible(has)
        self.empty.setVisible(not has)
        if has:
            self.table.selectRow(0)
        else:
            self.selected = None
            self.detail.set_alert(None)
            self.load(_ai().status, on_result=self._summary)

    def _summary(self, st: dict) -> None:
        active = sum(1 for p in st["patterns"].values() if p["active"])
        n = getattr(self, "_reviewed_today", self.reviewed)
        self.empty.set_text(f"Queue empty. You reviewed {n} case{'s' if n != 1 else ''} today. "
                            f"AI patterns active: {active} of {len(st['patterns'])}.")

    def _step(self, delta: int) -> None:
        rows = self.table.selectionModel().selectedRows()
        r = (rows[0].row() if rows else -1) + delta
        if 0 <= r < self.proxy.rowCount():
            self.table.selectRow(r)

    def _selected(self, *_):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        row = self.proxy.source_row(rows[0].row())
        self.selected = row["id"]
        if hasattr(self.ctx, "set_crumb"):
            self.ctx.set_crumb(self, f"Review Queue › {row['symbol']} · {row['pattern_type'].replace('_', ' ')}")
        rid = row["id"]
        self.load(_review_case, rid, on_result=lambda a: self.selected == rid and self._case(a))

    def _case(self, alert: dict) -> None:
        from desktop.widgets.components import fade_in
        self.detail.set_alert(alert)
        self.detail.view = self
        self.load(_ai_alerts().list_status_events, alert["id"],
                  on_result=lambda ev: self.detail.alert and self.detail.alert["id"] == alert["id"]
                  and self.detail.set_history(ev))
        # wait a moment: stepping quickly through cases with J / K must not queue a download for each one
        self.detail.set_context(None)
        QTimer.singleShot(CONTEXT_DELAY_MS, self, lambda: self._load_context(alert["id"]))
        fade_in(self.detail)

    def _load_context(self, alert_id: str) -> None:
        if self.selected == alert_id:
            self.load(_context, alert_id, on_result=lambda c: self.selected == alert_id and self.detail.set_context(c))

    def write_verdict(self, label: str) -> None:
        if not self.selected or not self.has_reviewer():
            return
        alert_id, notes = self.selected, self.notes.text().strip()
        pattern = next((self.model.row(i)["pattern_type"] for i in range(self.model.rowCount())
                        if self.model.row(i)["id"] == alert_id), None)
        self.notes.clear()
        self.load(_ai().submit_review, alert_id, label, self.reviewer, notes,
                  on_result=lambda res: self._written(res, pattern))

    def _written(self, res, pattern=None) -> None:
        from desktop.widgets.components import toast
        self.reviewed += 1
        try:
            st = res["status"]
            p = st["patterns"].get(pattern) or {}
            need = st["cold_start"]["min_verdicts"]
            from app.nirikshak_ai.models import readiness_text
            msg = (f"Verdict saved. AI for {pattern}: active (learned from {p.get('verdicts', 0)} verdicts)."
                   if p.get("active") else
                   f"Verdict saved. AI for {pattern}: " + readiness_text(p.get("verdicts", 0), p.get("confirmed", 0),
                                                                         p.get("false_positive", 0), need,
                                                                         st["cold_start"]["min_per_class"]) + ".")
        except Exception:
            msg = "Verdict saved."
        toast(self, msg, ai=True)
        self.refresh()


def _context(db, alert_id: str) -> dict:
    from app.services import context_service
    return context_service.context(db, alert_id)


def _ai_alerts():
    from app.services import alerts_service
    return alerts_service


# -- 2. Near-miss sampler ----------------------------------------------------------------------------------
NM_COLUMNS = [
    ("symbol", "Scrip", "text"), ("pattern_type", "Detector", "text"), ("threshold_name", "Threshold", "text"),
    ("value", "Value", "float3"), ("threshold_value", "Threshold value", "float3"),
    ("share_of_threshold", "Share of threshold", "share"), ("segment", "Segment", "text"),
    ("event_date", "Event date", "text"), ("source", "Source", "text"),
]


class NearMissView(_AiView):
    key = "nearmiss"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.info = InfoBanner("Near-misses: checks whose key value reached at least 70 % of the threshold but did not "
                          "fire — from the live scan, the end-of-day public-data detectors (source eod) and the "
                          "derivative detectors. They are NOT alerts. Reviewing a random sample is the only way to learn that a "
                          "threshold is too strict; reviews feed threshold proposals, not the AI estimate.")
        self.sample_btn = QPushButton("New random sample")
        self.sample_btn.clicked.connect(self.refresh)
        self.table, self.model, self.proxy = make_table(NM_COLUMNS, empty_text="No near-misses to review yet. They "
                                                        "are recorded by the scans and the daily cycle.")
        self.tables = [("near_misses", self.table)]
        buttons, self.buttons = self._verdict_buttons(self.review)
        head = QHBoxLayout()
        head.addWidget(self.info, 1)
        head.addWidget(self.sample_btn)
        lay = self.page()
        lay.addLayout(head)
        lay.addWidget(titled_card("Random sample", self.table, hint="bar: 70 % (empty) to 100 % (full) of the threshold",
                                  height=360), 1)
        lay.addLayout(buttons)
        self._shortcuts(self, self.review)

    def refresh(self) -> None:
        self.load(_ts().sample_rows, 20, on_result=self.model.set_rows)

    def review(self, label: str) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows or not self.has_reviewer():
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
        self.info = InfoBanner("CSV columns: order_ref, order_date, order_url, order_type (final|interim), symbol, "
                          "exchange, period_start, period_end, pattern_type, outcome (confirmed|dismissed). Each "
                          "row matches alerts of that scrip and pattern in the period; unmatched rows are listed, "
                          "never invented. SEBI verdicts override analyst verdicts.")
        self.result = QLabel("")
        self.matched, self.m_model, _ = make_table(MATCH_COLUMNS, empty_text="Choose a CSV to preview its matches.")
        self.unmatched, self.u_model, _ = make_table(UNMATCHED_COLUMNS, empty_text="No unmatched rows.")
        self.tables = [("sebi_matched", self.matched), ("sebi_unmatched", self.unmatched)]
        head = QHBoxLayout()
        self.pick_btn.setObjectName("primary")
        head.addWidget(self.result, 1)
        head.addWidget(self.pick_btn)
        head.addWidget(self.confirm_btn)
        self.review = OrderReview(self)
        self.tables.insert(0, ("sebi_orders", self.review.table))
        lay = self.page()
        lay.addWidget(titled_card("SEBI Order Review", self.review, hint="nothing is used until you confirm it"))
        lay.addWidget(self.info)
        lay.addLayout(head)
        lay.addWidget(titled_card("Matches (preview)", self.matched), 2)
        lay.addWidget(titled_card("Unmatched rows", self.unmatched), 1)

    def refresh(self) -> None:
        self.review.refresh()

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
KB_COLUMNS = [("version", "Version", "timeline"), ("created_at", "When (UTC)", "text"), ("event_type", "Event", "text"),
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
        self.table, self.model, self.proxy = make_table(KB_COLUMNS, empty_text="Nothing learned yet. Every verdict in "
                                                        "the Review Queue adds an event here.")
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
        self.real_names = QCheckBox("Real names (recorded)")
        self.real_names.setToolTip("Off: the export has tokens instead of reviewer names. On: real names, recorded in the Audit screen.")
        head = QHBoxLayout()
        head.addWidget(self.state, 1)
        head.addWidget(QLabel("Show"))
        head.addWidget(self.filter)
        actions = QHBoxLayout()
        for b in (self.rollback_btn, self.freeze_btn, self.unfreeze_btn, self.export_btn, self.real_names):
            actions.addWidget(b)
        actions.addStretch(1)
        diffrow = QHBoxLayout()
        diffrow.addWidget(QLabel("Diff version"))
        diffrow.addWidget(self.v1)
        diffrow.addWidget(QLabel("against"))
        diffrow.addWidget(self.v2)
        diffrow.addWidget(self.diff_btn)
        diffrow.addStretch(1)
        lay = self.page()
        lay.addLayout(head)
        lay.addWidget(InfoBanner("Every change to the AI's knowledge is a numbered, permanent event. Rollback writes a "
                            "new event and keeps history; frozen = verdicts are recorded but nothing is learned and "
                            "no threshold changes."))
        lay.addWidget(titled_card("Knowledge timeline", self.table, ai=True, hint="newest first", height=320), 2)
        lay.addLayout(actions)
        diff_card, dl = card("Compare versions", ai=True)
        dl.addLayout(diffrow)
        self.diff_text.setMinimumHeight(140)
        dl.addWidget(self.diff_text, 1)
        lay.addWidget(diff_card, 1)

    def refresh(self) -> None:
        et = EVENT_TYPES[self.filter.currentIndex()] or None
        self.load(_ai().kb_timeline, et, on_result=self.model.set_rows)
        self.load(_ai().status, on_result=self._state)

    def _state(self, st: dict) -> None:
        fz = st["frozen"]
        frozen = ", ".join(k for k, v in fz.items() if v) or "no"
        self.state.setText(f"Verdict-learning versions: {st['kb_version']} · learned from {st['learned']} verdicts · frozen: {frozen}")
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
            self.load(_ai().export_kb, path, self.reviewer, self.real_names.isChecked(), on_result=lambda r: self.state.setText(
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


class ProposalCard(QFrame):
    """One pending threshold change: old → new, the evidence behind it, Approve / Reject."""

    def __init__(self, p: dict, on_approve, on_reject, parent=None):
        super().__init__(parent)
        self.setObjectName("aiCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        top = QHBoxLayout()
        name = QLabel(p["threshold_name"])
        name.setObjectName("cardTitle")
        change = QLabel(f"{p['old']:.4g} → {p['new']:.4g}")
        change.setObjectName("mono")
        self.approve_btn, self.reject_btn = QPushButton("Approve…"), QPushButton("Reject…")
        self.approve_btn.setObjectName("primary")
        self.approve_btn.clicked.connect(lambda: on_approve(p))
        self.reject_btn.clicked.connect(lambda: on_reject(p))
        for w in (name, pill(p["segment"]), pill(p["direction"]), change):
            top.addWidget(w)
        top.addStretch(1)
        top.addWidget(self.approve_btn)
        top.addWidget(self.reject_btn)
        lay.addLayout(top)
        lay.addWidget(_note(p["reason"]))
        upper = p["precision_upper_90"]
        evidence = _note(f"Evidence: {p['reviewed_alerts']} reviewed alerts ({p['confirmed']} confirmed, "
                         f"{p['false_positive']} false positive), {p['near_miss_confirmed']} confirmed near-misses · "
                         f"precision 90 % upper bound {'—' if upper is None else format(upper, '.2f')} · KB v{p['version']}")
        evidence.setObjectName("muted")
        lay.addWidget(evidence)


class ThresholdProposalsView(_AiView):
    key = "thresholds"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.table, self.model, self.proxy = make_table(PROPOSAL_COLUMNS)
        self.overview, self.o_model, _ = make_table(OVERVIEW_COLUMNS)
        self.tables = [("threshold_proposals", self.table), ("thresholds_adapted", self.overview)]
        self.table.setParent(self)               # data for CSV export; the cards show it
        self.table.hide()
        self.cards = CardList()
        self.empty = EmptyState("No threshold proposals waiting. They need at least 20 reviewed samples.",
                                action="Open Review Queue", on_action=lambda: self.ctx.go_to("review"),
                                icon="sliders-horizontal", ai=True)
        lay = self.page()
        lay.addWidget(InfoBanner("Proposals come from reviewed alerts (precision posterior) and reviewed near-misses, per "
                            "segment (liquidity bucket | instrument type), at most 10 % per change, within fixed "
                            "limits, at most once per 7 days, never with fewer than 20 reviewed samples. Nothing "
                            "changes in the scans until a proposal is approved. Every adapted value is still an "
                            "UNVALIDATED_HEURISTIC."))
        lay.addWidget(self.empty)
        lay.addWidget(self.cards)
        lay.addWidget(titled_card("Current values: base and adapted", self.overview, height=320), 1)

    def _show(self, rows: list) -> None:
        self.model.set_rows(rows)
        self.cards.set_cards([ProposalCard(p, self.approve, self.reject) for p in rows])
        self.empty.setVisible(not rows)

    def refresh(self) -> None:
        self.load(_ts().pending_rows, on_result=self._show)
        self.load(_ts().overview_rows, on_result=self.o_model.set_rows)

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.proxy.source_row(rows[0].row()) if rows else None

    def approve(self, p=None) -> None:
        p = p or self._selected()
        if p and self.confirm("Approve threshold change",
                              f"Change {p['threshold_name']} for {p['segment']} from {p['old']:.4g} to "
                              f"{p['new']:.4g}? Live scans in this segment use the new value from the next scan."):
            self.load(_ts().approve, p["version"], self.reviewer or "desktop analyst", on_result=lambda _: self.refresh())

    def reject(self, p=None) -> None:
        p = p or self._selected()
        if p and self.confirm("Reject proposal", f"Reject the proposal for {p['threshold_name']} ({p['segment']})?"):
            self.load(_ts().reject, p["version"], self.reviewer or "desktop analyst", "rejected in the desktop",
                      on_result=lambda _: self.refresh())


# -- 6. AI Health ------------------------------------------------------------------------------------------
HEALTH_COLUMNS = [
    ("pattern", "Pattern", "text"), ("verdicts", "Verdicts", "int"), ("confirmed", "Confirmed", "int"),
    ("false_positive", "False positive", "int"), ("active", "Model", "status"), ("weights", "Ensemble weights", "text"),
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
        self.t_verdicts, self.t_learned = KpiTile("Verdicts recorded", ai=True), KpiTile("Learned", ai=True)
        self.t_kb, self.t_frozen = KpiTile("Verdict-learning versions", ai=True), KpiTile("Frozen", ai=True)
        tiles = QHBoxLayout()
        for t in (self.t_verdicts, self.t_learned, self.t_kb, self.t_frozen):
            tiles.addWidget(t)
        self.table, self.model, self.proxy = make_table(HEALTH_COLUMNS)
        self.tables = [("ai_health", self.table)]
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._plot())
        self.plot = pg.PlotWidget()
        theme.style_plot(self.plot)
        self.plot.setMaximumHeight(320)
        self.plot.setLabel("bottom", "predicted probability (bin mean)", color=theme.css("text.muted"))
        self.plot.setLabel("left", "share confirmed", color=theme.css("text.muted"))
        self._fix_axes()
        self.curve_note = _note("")
        self.fusion_note = _note("")
        self._status = None
        self.empty = EmptyState("AI not trained yet. Every verdict in the Review Queue teaches it.",
                                action="Open Review Queue", on_action=lambda: self.ctx.go_to("review"),
                                icon="sparkles", ai=True)
        self.empty.hide()
        lay = self.page()
        lay.addWidget(self.banner)
        lay.addWidget(self.alarm)
        lay.addLayout(tiles)
        lay.addWidget(InfoBanner("Prequential metrics: each verdict is predicted before the model learns from it. "
                            "Metrics are over the last N verdicts of each pattern (N shown). " + AI_MEANING))
        lay.addWidget(self.empty)
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(12)
        bl.addWidget(titled_card("Models by pattern", self.table, ai=True))
        bl.addWidget(titled_card("Calibration", self.curve_note, self.plot, ai=True, height=280))
        lay.addWidget(self.body)
        lay.addWidget(self.fusion_note)
        lay.addStretch(1)

    def refresh(self) -> None:
        self.load(_ai().status, on_result=self._show)

    def _show(self, st: dict) -> None:
        self._status = st
        self._show_demo(self.banner, st["learned"], st["learned_demo"])
        self.t_verdicts.set(st["verdicts_recorded"])
        self.t_learned.set(st["learned"], "", f"{st['weak_labels']} weak labels (separate head)")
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
        from app.nirikshak_ai.models import readiness_text
        cs = st["cold_start"]
        rows = []
        for p, d in sorted(st["patterns"].items()):
            r = d["rolling"]
            rows.append({"pattern": p, "verdicts": d["verdicts"], "confirmed": d["confirmed"],
                         "false_positive": d["false_positive"],
                         "active": "active" if d["active"] else
                         "not yet trained (" + readiness_text(d["verdicts"], d["confirmed"], d["false_positive"],
                                                              cs["min_verdicts"], cs["min_per_class"]) + ")",
                         "weights": ", ".join(f"{k} {v:.2f}" for k, v in d["ensemble_weights"].items()),
                         "window": r["n"], "log_loss": r["log_loss"], "brier": r["brier"],
                         "precision": r["precision_at_0_5"], "ece": r["ece"],
                         "drift": f"{d['drift']['events']} event(s)" if d["drift"] and d["drift"]["events"] else "—"})
        self.model.set_rows(rows)
        self.empty.setVisible(not rows)
        self.body.setVisible(bool(rows))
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
        self.plot.plot([0, 1], [0, 1], pen=pg.mkPen(theme.color("series.baseline"), style=Qt.PenStyle.DashLine))
        if curve:
            self.plot.plot([b["mean_p"] for b in curve], [b["frac_pos"] for b in curve], pen=pg.mkPen(theme.color("series.gold"), width=2),
                           symbol="o", symbolSize=6, symbolBrush=theme.color("series.gold"), symbolPen=None)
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


class ClusterCard(QFrame):
    """One cluster: its common peer-residual profile as diverging bars, recent members, promote / dismiss."""

    def __init__(self, r: dict, on_promote, on_dismiss, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        top = QHBoxLayout()
        title = QLabel(r["name"] or f"Cluster {r['id']}")
        title.setObjectName("cardTitle")
        top.addWidget(title)
        top.addWidget(pill(r["status"]))
        seen = QLabel(f"{r['members']} members · seen in {r['weeks']} week(s) since {r['first_week'] or '—'}")
        seen.setObjectName("muted")
        top.addWidget(seen)
        top.addStretch(1)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name for the new pattern")
        self.promote_btn, self.dismiss_btn = QPushButton("Name and promote…"), QPushButton("Dismiss…")
        self.promote_btn.clicked.connect(lambda: on_promote(r, self.name.text().strip()))
        self.dismiss_btn.clicked.connect(lambda: on_dismiss(r))
        lay.addLayout(top)
        body = QHBoxLayout()
        body.setSpacing(16)
        self.profile = ProfileBars([(k.replace("_pz", "").replace("_", " "), v) for k, v in r["profile"].items()
                                    if v is not None])
        body.addWidget(self.profile, 3)
        self.members = _note("Recent members\n" + "\n".join(f"{d}  {s}" for d, s in r["recent_members"]))
        self.members.setObjectName("muted")
        self.members.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        body.addWidget(self.members, 2)
        lay.addLayout(body)
        actions = QHBoxLayout()
        actions.addWidget(self.name, 1)
        actions.addWidget(self.promote_btn)
        actions.addWidget(self.dismiss_btn)
        lay.addLayout(actions)


class EmergingPatternsView(_AiView):
    key = "emerging"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.table, self.model, self.proxy = make_table(EMERGING_COLUMNS)
        self.tables = [("emerging_patterns", self.table)]
        self.table.setParent(self)               # data for CSV export; the cards show it
        self.table.hide()
        self.cards = CardList()
        self.empty = EmptyState("No clusters yet. They build up from the weekly run of the daily cycle.",
                                action="Open Daily Briefing", on_action=lambda: self.ctx.go_to("briefing"),
                                icon="sparkles")
        lay = self.page()
        lay.addWidget(InfoBanner("Each week, instrument-days with a high L3 anomaly that no rule detector explains are "
                            "clustered by their peer-residual profile. A cluster seen in at least 3 weeks with at least "
                            "5 members becomes a candidate. Nothing is named or promoted automatically: a promoted "
                            "pattern gets its own verdict learner, and its later matches in the daily cycle become "
                            "alerts to review. A similar profile is NOT a finding of manipulation."))
        lay.addWidget(self.empty)
        lay.addWidget(self.cards)
        lay.addStretch(1)

    def refresh(self) -> None:
        self.run(_emerging_rows, self._show)

    def _show(self, rows: list) -> None:
        for r in rows:
            r["profile_text"] = ", ".join(f"{k.replace('_pz', '')} {v:+.1f}" for k, v in r["profile"].items()
                                          if v is not None)
        self.model.set_rows(rows)
        self.cards.set_cards([ClusterCard(r, self.promote, self.dismiss) for r in rows])
        self.empty.setVisible(not rows)

    def promote(self, r: dict, name: str) -> None:
        if name and self.confirm("Promote pattern", f"Promote cluster {r['id']} as '{name}'? Its matches "
                                                          "in the daily cycle will become alerts to review."):
            self.load(_promote, r["id"], name, self.reviewer or "desktop analyst", on_result=lambda _: self.refresh())

    def dismiss(self, r: dict) -> None:
        if self.confirm("Dismiss cluster", f"Dismiss cluster {r['id']}? It is kept so the same profile "
                                                 "doesn't come back as new."):
            self.load(_dismiss, r["id"], self.reviewer or "desktop analyst", on_result=lambda _: self.refresh())
