"""
The investigation page shared by Alerts (detail panel) and the Review Queue (focus mode)
(NIRIKSHAK_UI_REDESIGN.md §7.2): header with pills, EvidenceChart, "Why it was flagged" with key numbers
highlighted, "Compared with peers", the gold AI card, the status-history timeline, and a sticky action bar
supplied by the screen. Every DB / market-data read runs in a worker.
"""
from __future__ import annotations

import html
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea, QTextEdit, QVBoxLayout, QWidget,
)

from desktop import theme
from desktop.views.fingerprints import ResemblesCard
from desktop.widgets.common import Banner
from desktop.widgets.components import (
    EmptyState, EvidenceChart, ai_chip, card, pill, progress_bar, section_label, severity_pill, source_pill,
)

# key numbers: with a unit (3.2×, +6.08%, 5.9σ) or an explicit sign (+2.14) — not dates or tier tags
NUMBER = re.compile(r"[+−-]?₹?\d[\d,]*(?:\.\d+)?\s?(?:×|%|σ)|(?<![\w-])[+−]\d[\d,]*(?:\.\d+)?")
HONESTY = ("This alert is a statistical outlier flag. It is not a finding of manipulation. SEBI PFUTP regulation "
           "references appear only in the draft SAR export, labelled informational and unverified.")


def highlight(text: str) -> str:
    """Explanation as HTML with the key numbers in mono teal (e.g. 3.2× baseline, +6.08%)."""
    out, last = [], 0
    for m in NUMBER.finditer(text or ""):
        out.append(html.escape(text[last:m.start()]))
        out.append(f'<span style="font-family:\'{theme.MONO_FONT}\'; color:{theme.css("accent.teal")}; '
                   f'font-weight:600">{html.escape(m.group(0))}</span>')
        last = m.end()
    out.append(html.escape((text or "")[last:]))
    return "".join(out).replace("\n", "<br>")


def _ai_context(db, alert_id: str) -> dict:
    from app.services import ai_service
    a = ai_service.assess(db, alert_id)
    return {"status": a["status"], "probability": a.get("probability"), "trained_on_n": a.get("trained_on_n"),
            "needed": a.get("needed"), "kb_version": a.get("kb_version"), "top_features": a.get("top_features") or [],
            "similar": (a.get("similar_cases") or {}).get("cases") or [],
            "similar_reason": (a.get("similar_cases") or {}).get("reason", ""), "readiness": a.get("readiness"),
            "trained_on_demo": a.get("trained_on_demo")}


def _market(symbol: str, event_date) -> dict:
    from app.services import instruments_service
    out = {"prices": [], "peers": []}
    try:
        out["prices"] = instruments_service.price_window(symbol, event_date)
    except Exception:          # no market store / data folder: the chart shows its empty state
        pass
    try:
        out["peers"] = instruments_service.peer_comparison(symbol, event_date)
    except Exception:
        pass
    return out


class RichText(QLabel):
    """Read-only rich text that is exactly as tall as its content (QTextEdit-like setHtml / toPlainText)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("richText")
        self.setWordWrap(True)
        self.setTextFormat(Qt.RichText)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)

    def setHtml(self, html: str) -> None:
        self.setText(html)

    def toPlainText(self) -> str:
        from PySide6.QtGui import QTextDocument
        doc = QTextDocument()
        doc.setHtml(self.text())
        return doc.toPlainText()


class InvestigationPanel(QWidget):
    """`view` is the owning BaseView (it runs the workers); `actions` is the sticky action-bar widget."""

    def __init__(self, view, actions: QWidget, parent=None):
        super().__init__(parent)
        self.view = view
        self.alert = None
        body = QWidget()
        b = QVBoxLayout(body)
        b.setContentsMargins(0, 0, 8, 0)
        b.setSpacing(14)
        # 1 header
        self.title = QLabel("Select an alert")
        self.title.setObjectName("detailTitle")
        self.pills = QHBoxLayout()
        self.pills.setSpacing(6)
        self.meta = QLabel("")
        self.meta.setObjectName("muted")
        self.meta.setWordWrap(True)
        self.sample = Banner("SAMPLE DATA — synthetic demo row, not a real detection.", kind="sample")
        self.sample.hide()
        self.scores = QLabel("")
        self.scores.setObjectName("scores")
        self.scores.setTextFormat(Qt.PlainText)
        self.scores.setWordWrap(True)
        b.addWidget(self.title)
        b.addLayout(self.pills)
        b.addWidget(self.meta)
        b.addWidget(self.sample)
        # 2 evidence chart
        chart_card, cl = card("Price and volume around the event", hint="60 stored trading days · unadjusted")
        self.chart = EvidenceChart()
        self.chart.setMinimumHeight(300)          # the panel scrolls; the chart never squashes below this
        self.chart.setMaximumHeight(340)
        cl.addWidget(self.chart)
        b.addWidget(chart_card)
        # 3 why it was flagged
        why_card, wl = card("Why it was flagged")
        self.explanation = RichText()             # sized to its text: no empty box under a one-line reason
        wl.addWidget(self.explanation)
        wl.addWidget(self.scores)
        wl.addWidget(Banner(HONESTY, kind="info"))
        b.addWidget(why_card)
        # context checks: shown by the Review Queue only
        self.context_card, xl = card("Context checks", hint="✅ ordinary · ⚠️ look closer · — no data or nothing found")
        self.context = RichText()
        self.suggestion = QLabel("")
        self.suggestion.setWordWrap(True)
        self.suggestion.setTextFormat(Qt.PlainText)
        sug_note = QLabel("A suggestion only, not a verdict. Open the sources before you decide.")
        sug_note.setObjectName("muted")
        sug_note.setWordWrap(True)
        for w in (self.context, self.suggestion, sug_note):
            xl.addWidget(w)
        self.context_card.hide()
        b.addWidget(self.context_card)
        self.resembles = ResemblesCard(view)
        b.addWidget(self.resembles.frame)
        # 4 compared with peers + 5 AI card, side by side
        row = QBoxLayout(QBoxLayout.LeftToRight)     # stacked on narrow panels (see resizeEvent)
        row.setSpacing(12)
        self.pair_row = row
        peer_card, self.peer_lay = card("Compared with peers", hint="z vs own baseline")
        self.peer_grid = QGridLayout()
        self.peer_grid.setHorizontalSpacing(16)
        self.peer_lay.addLayout(self.peer_grid)
        self.peer_note = QLabel("")
        self.peer_note.setObjectName("muted")
        self.peer_note.setWordWrap(True)
        self.peer_lay.addWidget(self.peer_note)
        self.peer_lay.addStretch(1)
        self.ai_frame, self.ai_lay = card("Nirikshak AI", ai=True)
        self.ai_body = QVBoxLayout()
        self.ai_body.setSpacing(8)
        self.ai_lay.addLayout(self.ai_body)
        self.ai_lay.addStretch(1)
        row.addWidget(peer_card, 1)
        row.addWidget(self.ai_frame, 1)
        b.addLayout(row)
        # 6 status history + evidence log
        hist_card, hl = card("Status history")
        self.history = QTextEdit()
        self.history.setReadOnly(True)
        self.history.setFrameShape(QFrame.NoFrame)
        self.history.setMaximumHeight(160)
        hl.addWidget(self.history)
        b.addWidget(hist_card)
        ev_card, el = card("Evidence log", hint="opening it is recorded in the evidence-access audit log")
        self.evidence_info = QLabel("The evidence log lists the exact order records behind this alert. "
                                    "Opening it is recorded in the evidence-access audit log.")
        self.evidence_info.setWordWrap(True)
        self.evidence_info.setObjectName("muted")
        self.evidence = QPlainTextEdit()
        self.evidence.setReadOnly(True)
        self.evidence.setMaximumHeight(140)
        el.addWidget(self.evidence_info)
        self.evidence_row = QHBoxLayout()
        el.addLayout(self.evidence_row)
        el.addWidget(self.evidence)
        b.addWidget(ev_card)
        b.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.empty = EmptyState("Select a case to investigate it.", icon="search")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(scroll, 1)
        lay.addWidget(self.empty, 1)
        lay.addWidget(actions)
        self.scroll = scroll
        self.set_alert(None)

    # ── content ──────────────────────────────────────────────────────────────
    def resizeEvent(self, e) -> None:
        self.pair_row.setDirection(QBoxLayout.LeftToRight if e.size().width() >= 880 else QBoxLayout.TopToBottom)
        super().resizeEvent(e)

    def set_alert(self, alert) -> None:
        same = bool(alert and self.alert and alert["id"] == self.alert["id"])
        self.alert = alert
        self.scroll.setVisible(alert is not None)
        self.empty.setVisible(alert is None)
        if not same:
            self.evidence.clear()
            self.history.clear()
        if not alert:
            self.title.setText("Select an alert")
            self.sample.hide()
            for w in (self.meta, self.scores):
                w.setText("")
            self.explanation.clear()
            return
        self.title.setText(alert.get("instrument_symbol") or alert.get("symbol") or "—")
        while self.pills.count():
            w = self.pills.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.pills.addWidget(pill(alert["pattern_type"].replace("_", " ")))
        self.pills.addWidget(severity_pill(alert["severity"]))
        self.pills.addWidget(source_pill(alert.get("source") or ""))
        if (alert.get("occurrences") or 1) > 1:
            self.pills.addWidget(pill(f"seen {alert['occurrences']}×"))
        self.pills.addStretch(1)
        self.sample.setVisible(bool(alert.get("is_sample_data")))
        self.meta.setText(
            f"Event date {alert.get('event_date') or '—'}   ·   status {alert.get('status', '—')}   ·   "
            f"severity {str(alert['severity']).upper()}   ·   source {alert.get('source')}"
        )
        self._rule_line = f"Rule Score: {alert['score']:.4f}  (statistical heuristic — not a manipulation probability)"
        self.scores.setText(self._rule_line + "\nNirikshak AI: …")
        self.explanation.setHtml(highlight(alert.get("explanation") or ""))
        if not same:
            self._set_ai_loading()
            self._load_context(alert)

    def _load_context(self, alert: dict) -> None:
        aid, sym, day = alert["id"], alert.get("instrument_symbol") or alert.get("symbol"), alert.get("event_date")
        current = lambda: self.alert is not None and self.alert["id"] == aid
        self.view.run(lambda: _market(sym, day), lambda m: current() and self._market(m, day))
        self.resembles.load(sym, day, current)
        self.view.load(_ai_context, aid, on_result=lambda a: current() and self._ai(a))

    def _market(self, m: dict, day) -> None:
        self.chart.set_series(m["prices"], day)
        while self.peer_grid.count():
            w = self.peer_grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        if not m["peers"]:
            self.peer_note.setText("No stored peer residuals for this day — run the daily cycle to compare this "
                                   "stock with its peer group.")
            return
        for c, h in enumerate(("", "this stock", "peer median", "vs peers")):
            lab = QLabel(h)
            lab.setObjectName("muted")
            self.peer_grid.addWidget(lab, 0, c, alignment=Qt.AlignRight if c else Qt.AlignLeft)
        for r, p in enumerate(m["peers"], start=1):
            self.peer_grid.addWidget(QLabel(p["feature"]), r, 0)
            for c, key in enumerate(("stock_z", "peer_median_z", "vs_peers_z"), start=1):
                v = p[key]
                lab = QLabel("—" if v is None else f"{v:+.1f}σ")
                lab.setObjectName("mono")
                if key == "vs_peers_z" and v is not None and abs(v) >= 2:
                    lab.setStyleSheet(f"color: {theme.css('accent.teal')}; font-weight: 600;")
                self.peer_grid.addWidget(lab, r, c, alignment=Qt.AlignRight)
        p0 = m["peers"][0]
        self.peer_note.setText(f"Residuals of {p0['day']} · {p0['peers']} peers in its group.")

    def _set_ai_loading(self) -> None:
        self._clear_ai()
        lab = QLabel("Loading the AI assessment…")
        lab.setObjectName("muted")
        self.ai_body.addWidget(lab)

    def _clear_ai(self) -> None:
        while self.ai_body.count():
            item = self.ai_body.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                lay = item.layout()
                while lay.count():
                    w = lay.takeAt(0).widget()
                    if w:
                        w.deleteLater()

    def _ai(self, a: dict) -> None:
        self._clear_ai()
        line = (f"{a['probability']:.0%} estimated probability an analyst/SEBI would confirm"
                if a["status"] == "active" and a["probability"] is not None else f"not trained yet ({a.get('readiness') or '—'})")
        self.scores.setText(f"{self._rule_line}\nNirikshak AI: {line}")
        if a["status"] == "active" and a["probability"] is not None:
            big = QLabel(f"{a['probability']:.0%}")
            big.setObjectName("kpiValue")
            big.setProperty("ai", True)
            self.ai_body.addWidget(big)
            self.ai_body.addWidget(QLabel("estimated probability an analyst/SEBI would confirm"))
            info = QLabel(f"learned from {a['trained_on_n']} human/SEBI verdicts · KB v{a['kb_version']}. "
                          "Not a legal determination.")
            info.setObjectName("muted")
            info.setWordWrap(True)
            self.ai_body.addWidget(info)
            if a["top_features"]:
                tf = QLabel("Main factors: " + ", ".join(f["name"] for f in a["top_features"][:3]))
                tf.setWordWrap(True)
                self.ai_body.addWidget(tf)
        else:
            need, n = a.get("needed") or 30, a.get("trained_on_n") or 0
            lab = QLabel(f"AI not trained yet for this pattern: {a.get('readiness') or f'{n}/{need} verdicts'}")
            lab.setWordWrap(True)
            self.ai_body.addWidget(lab)
            self.ai_body.addWidget(progress_bar(n, need, ai=True))
        if a.get("trained_on_demo"):
            demo = QLabel("Trained on synthetic/demo verdicts.")
            demo.setObjectName("muted")
            self.ai_body.addWidget(demo)
        self.ai_body.addWidget(section_label("Similar past cases", ai=True))
        if a["similar"]:
            row = QHBoxLayout()
            row.setSpacing(6)
            for c in a["similar"][:5]:
                label = {"confirmed_manipulation": "confirmed", "false_positive": "false positive"}.get(c["label"],
                                                                                                    c["label"])
                row.addWidget(ai_chip(f"{label} · {c['similarity']:.2f}",
                                      on_click=lambda _=False, i=c["alert_id"]: self.view.ctx.show_alert(i)))
            row.addStretch(1)
            self.ai_body.addLayout(row)
        else:
            none = QLabel(a.get("similar_reason") or "No reviewed cases yet.")
            none.setObjectName("muted")
            self.ai_body.addWidget(none)

    def set_context(self, c) -> None:
        """c: context_service.context(); None = still loading."""
        self.suggestion.setText(c["suggestion"] if c else "")
        if c is None:
            self.context.setText("Checking…")
            return
        icon, muted = {"ok": "✅", "warn": "⚠️", "unclear": "⚠️", "none": "—"}, theme.css("text.muted")
        self.context.setHtml("<table cellspacing='0' cellpadding='4'>" + "".join(
            f"<tr><td>{icon[x['status']]}</td><td><b>{html.escape(x['label'])}</b></td><td>{html.escape(x['text'])} "
            f"<span style='color:{muted}'>Source: {html.escape(x['source'])}</span></td></tr>" for x in c["checks"])
            + "</table>")

    def set_history(self, events: list) -> None:
        if not events:
            self.history.setPlainText("No status changes recorded yet.")
            return
        teal, muted = theme.css("accent.teal"), theme.css("text.muted")
        rows = []
        for e in events:
            when = (e.get("created_at") or "")[:19].replace("T", " ")
            if e["kind"] == "legacy_note":
                head, body = "note (moved from an older version)", e["reason"]
            elif e["kind"] == "correction":
                head, body = f"corrected by {e['actor']}", e["reason"]
            else:
                outcome = f" · outcome: {e['outcome']}" if e.get("outcome") else ""
                head = f"{e['from_status']} → {e['to_status']} by {e['actor']}{outcome}"
                body = e["reason"]
            rows.append(f'<p style="margin:0 0 8px 0"><span style="color:{teal}">●</span> <b>{html.escape(head)}</b>'
                        f'<br><span style="color:{muted}">{when} UTC</span><br>{html.escape(body)}</p>')
        self.history.setHtml("".join(rows))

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
