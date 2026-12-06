"""
Home → "Analyst Cockpit" (NIRIKSHAK_UI_REDESIGN.md §7.1): what to look at next.

  header      date · NSE session · market regime, and "Start review (n)"
  KPI tiles   open alerts (severity mix) · reviewed today / target · AI readiness (gold) · last scan · data freshness
  left        Analyst focus: the top 5 open cases by case priority, as cards
  right       scan activity (last 20 scans) and AI learning (gold: verdicts per pattern toward 30)
  bottom      the honesty banner

Dropped from the HTML on purpose (fabricated numbers): "Quantified Retail Harm at Risk" and the "SHA-256 sealed /
evidentiary standards for prosecution" architecture note.
"""
import re
from datetime import datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from app.services import alerts_service, instruments_service, scan_service
from desktop.views.base import BaseView
from desktop.views.watchlist import RESULT_COLUMNS, scan_result_rows, scan_summary
from desktop.widgets.common import ScanRunChart, make_table
from desktop.widgets.components import (
    EmptyState, InfoBanner, KpiTile, ProgressRing, SeverityMixBar, Sparkline, ai_chip, card, pill, progress_bar,
    section_label, severity_pill, source_pill,
)

OPEN = ("open", "investigating")
FOCUS_N = 5
HONESTY = ("Every alert is a statistical outlier for analyst review — not a finding of manipulation and not a legal "
           "or regulatory determination.")


def _ist_now():
    import pytz
    return datetime.now(pytz.timezone("Asia/Kolkata"))


def _why(explanation: str) -> str:
    """The strongest reason: the first sentence of the detector explanation, without tags."""
    text = re.sub(r"\[[^\]]*\]\s*", "", explanation or "").strip()
    first = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return (first[:157] + "…") if len(first) > 160 else first


def _safe(fn, default=None):
    try:
        return fn()
    except Exception as e:      # one missing part (no market data, no AI tables…) never breaks Home
        return {"error": str(e)[:200]} if default is None else default


def home_snapshot(db, include_demo: bool, review_target: int = 20) -> dict:
    """Everything Home shows, in one worker call (plain dicts only)."""
    from app.db.models import Alert, Verdict

    alerts = alerts_service.list_alerts(db, page_size=500, include_demo=include_demo)["items"]
    open_alerts = [a for a in alerts if a["status"] in OPEN]
    now = _ist_now()
    today = now.date()

    def per_day(dates):
        days = [today - timedelta(days=i) for i in range(6, -1, -1)]
        return [sum(1 for d in dates if d == day) for day in days]

    def ist_date(dt):
        import pytz
        return dt.replace(tzinfo=pytz.utc).astimezone(pytz.timezone("Asia/Kolkata")).date() if dt else None

    def reviews():
        rows = db.query(Verdict.created_at).all()
        dates = [ist_date(r[0]) for r in rows]
        return {"today": sum(1 for d in dates if d == today), "yesterday": sum(1 for d in dates if d == today - timedelta(1)),
                "spark": per_day(dates), "target": review_target, "total": len(rows)}

    def detected():
        q = db.query(Alert.detected_at)
        if not include_demo:
            q = q.filter(Alert.source != "synthetic_demo")
        dates = [ist_date(r[0]) for r in q.all()]
        return {"spark": per_day(dates), "today": sum(1 for d in dates if d == today),
                "yesterday": sum(1 for d in dates if d == today - timedelta(1))}

    def ai():
        from app.services import ai_service
        st = ai_service.status(db)
        need = st["cold_start"]["min_verdicts"]
        patterns = {p: d["verdicts"] for p, d in st["patterns"].items()}
        for a in alerts:                         # patterns that exist but have no verdicts yet
            patterns.setdefault(a["pattern_type"], 0)
        active = [p for p, d in st["patterns"].items() if d["active"]]
        return {"active": len(active), "patterns": len(patterns), "need": need, "kb_version": st["kb_version"],
                "learned": st["learned"], "learned_demo": st["learned_demo"],
                "bars": sorted(patterns.items(), key=lambda kv: (-kv[1], kv[0]))[:7],
                "active_set": active}

    def focus():
        from app.services import ai_service
        q = ai_service.review_queue(db, limit=10_000, order="urgent")
        rows = q["rows"]
        if not include_demo:                 # same rule as the open-alerts tile
            rows = [r for r in rows if r["source"] != "synthetic_demo"]
        pending = len(rows)
        by_id = {a["id"]: a for a in alerts}
        out = []
        for r in rows[:FOCUS_N]:
            a = by_id.get(r["id"]) or {}
            spark = _safe(lambda: [p["close"] for p in instruments_service.price_window(
                r["symbol"], r["event_date"], before=20, after=0)], default=[])
            out.append({**r, "why": _why(a.get("explanation", "")), "spark": spark,
                        "is_sample_data": a.get("is_sample_data", False), "status": a.get("status")})
        return {"cases": out, "pending": pending}

    def freshness():
        from app.ingest.state import IngestState
        from app.platform.profile import get_platform
        p = get_platform()
        days = p.market_store.dates("cm_bhavcopy")
        gate = IngestState(p.data_dir).results("cm_bhavcopy")
        last_gate = gate[-1] if gate else None
        return {"last_day": days[-1].isoformat() if days else None, "days": len(days),
                "gate": None if last_gate is None else ("ok" if last_gate["passed"] else "failed")}

    def regime():
        from app.services.daily_service import latest_briefing
        b = latest_briefing() or {}
        return {"regime": (b.get("drift") or {}).get("regime"), "day": b.get("day")}

    return {
        "alerts": alerts, "open": len(open_alerts),
        "by_sev": {s: sum(1 for a in open_alerts if a["severity"] == s) for s in ("critical", "high", "medium", "low")},
        "scan_status": scan_service.scan_status(db),
        "scan_runs": scan_service.scan_runs(db, 30)["runs"],
        "reviews": _safe(reviews), "detected": _safe(detected), "ai": _safe(ai), "focus": _safe(focus),
        "freshness": _safe(freshness), "regime": _safe(regime),
    }


class FocusCard(QWidget):
    """One case: symbol (large), pattern + severity pills, the one-line why, a 20-day sparkline, Open."""

    def __init__(self, case: dict, on_open, parent=None):
        super().__init__(parent)
        frame, lay = card()
        frame.setCursor(Qt.PointingHandCursor)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(frame)
        top = QHBoxLayout()
        top.setSpacing(8)
        sym = QLabel(case["symbol"])
        sym.setObjectName("cardTitle")
        sym.setStyleSheet("font-size: 18px;")
        top.addWidget(sym)
        top.addWidget(pill(case["pattern_type"].replace("_", " ")))
        top.addWidget(severity_pill(case["severity"]))
        top.addStretch(1)
        prio = QLabel(f"priority {case['case_priority']:.2f}")
        prio.setObjectName("mono")
        prio.setToolTip("case priority — from: " + (case.get("breakdown") or "—"))
        top.addWidget(prio)
        self.open_button = QPushButton("Open")
        self.open_button.setObjectName("primary")
        self.open_button.clicked.connect(lambda: on_open(case["id"]))
        top.addWidget(self.open_button)
        lay.addLayout(top)
        mid = QHBoxLayout()
        why = QLabel(case["why"] or "—")
        why.setWordWrap(True)
        why.setObjectName("viewSubtitle")
        mid.addWidget(why, 3)
        spark = Sparkline(case.get("spark") or [], height=32)
        spark.setToolTip("close, last 20 stored trading days (unadjusted)" if case.get("spark") else
                         "no stored price history for this symbol")
        mid.addWidget(spark, 1)
        lay.addLayout(mid)
        bottom = QHBoxLayout()                 # provenance row: source / sample-data pills, event, AI
        bottom.setSpacing(8)
        bottom.addWidget(source_pill(case.get("source") or ""))
        if case.get("is_sample_data"):
            bottom.addWidget(pill("SAMPLE DATA"))
        meta = QLabel(f"event {case['event_date'] or '—'} · AI {case['ai']}")
        meta.setObjectName("muted")
        meta.setWordWrap(True)
        bottom.addWidget(meta, 1)
        lay.addLayout(bottom)


class HomeView(BaseView):
    key = "home"
    auto_refresh = True

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        go = self.ctx.go_to
        # ── header ──
        self.headline = QLabel("…")
        self.headline.setObjectName("viewSubtitle")
        self.headline.setWordWrap(True)
        self.review_button = QPushButton("Start review")
        self.review_button.setObjectName("primary")
        self.review_button.clicked.connect(lambda: go("review"))
        self.scan_button = QPushButton("▶ Scan now")
        self.scan_button.setToolTip("Scan the first watchlist symbols now (needs a Fyers session).")
        self.scan_button.clicked.connect(self.ctx.scan_now)
        self.scan_status = QLabel("")
        self.scan_status.setObjectName("muted")
        head = QHBoxLayout()
        head.addWidget(self.headline, 1)
        head.addWidget(self.scan_status)
        head.addWidget(self.scan_button)
        head.addWidget(self.review_button)
        from desktop.widgets.common import Banner
        self.demo_banner = Banner("DEMO mode: synthetic sample data is included and labelled SAMPLE DATA.",
                                  kind="sample")

        # ── KPI tiles ──
        self.tile_open = KpiTile("Open alerts", on_click=lambda: go("alerts"), tip="Open Alerts")
        self.sev_mix = SeverityMixBar()
        self.tile_open.below.addWidget(self.sev_mix)
        self.tile_reviewed = KpiTile("Reviewed today", on_click=lambda: go("review"), tip="Open the Review Queue")
        self.reviewed_bar = progress_bar(0, 20)
        self.tile_reviewed.below.addWidget(self.reviewed_bar)
        self.tile_ai = KpiTile("AI readiness", ai=True, on_click=lambda: go("aihealth"), tip="Open AI Health")
        self.ai_ring = ProgressRing(ai=True, size=60)
        self.tile_ai.extra.addWidget(self.ai_ring)
        self.tile_scan = KpiTile("Last scan", on_click=lambda: go("system"), tip="Open System")
        self.tile_fresh = KpiTile("Data freshness", on_click=lambda: go("sources"), tip="Open Sources")
        tiles = QGridLayout()
        tiles.setHorizontalSpacing(12)
        tiles.setVerticalSpacing(12)
        self.tiles, self._tile_cols = tiles, 0
        self._reflow_tiles(5)

        # ── left: analyst focus ──
        self.focus_list = QVBoxLayout()
        self.focus_list.setSpacing(10)
        focus_body = QWidget()
        fb = QVBoxLayout(focus_body)
        fb.setContentsMargins(0, 0, 0, 0)
        fb.addLayout(self.focus_list)
        fb.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(focus_body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.focus_scroll = scroll
        self.focus_empty = EmptyState("Nothing waiting for review. New cases appear here after a scan or the daily "
                                      "cycle.", action="Run daily cycle",
                                      on_action=lambda: (go("briefing"),
                                                         getattr(self.ctx.views.get("briefing"), "run_cycle",
                                                                 lambda: None)()), icon="inbox")
        self.focus_empty.hide()
        left = QVBoxLayout()
        left.setSpacing(10)
        left.addWidget(section_label("Analyst focus — top cases by case priority"))
        left.addWidget(scroll, 1)
        left.addWidget(self.focus_empty, 1)

        # ── right: scan activity + AI learning ──
        self.chart = ScanRunChart()
        self.results, self.results_model, _ = make_table(RESULT_COLUMNS)
        self.results.setMaximumHeight(150)
        self.results.hide()
        scan_card, sc = card("Scan activity", hint="last 20 scans")
        sc.addWidget(self.chart, 1)
        sc.addWidget(self.results)
        self.ai_card, self.ai_lay = card("AI learning", ai=True, hint="verdicts per pattern toward activation")
        self.ai_rows = QVBoxLayout()
        self.ai_rows.setSpacing(8)
        self.ai_lay.addLayout(self.ai_rows)
        self.ai_empty = EmptyState("AI not trained yet — every verdict in the Review Queue teaches it.",
                                   action="Open Review Queue", on_action=lambda: go("review"), icon="sparkles",
                                   ai=True)
        self.ai_lay.addWidget(self.ai_empty)
        self.ai_lay.addStretch(1)
        right_body = QWidget()
        right = QVBoxLayout(right_body)
        right.setContentsMargins(0, 0, 4, 0)
        right.setSpacing(12)
        right.addWidget(scan_card, 1)
        right.addWidget(self.ai_card, 1)
        right_scroll = QScrollArea()              # short windows: the right column scrolls instead of squashing
        right_scroll.setWidget(right_body)
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QScrollArea.NoFrame)
        right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        body = QHBoxLayout()
        body.setSpacing(20)
        body.addLayout(left, 6)
        body.addWidget(right_scroll, 4)

        self.tables = [("Scan results", self.results)]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(16)
        layout.addLayout(head)
        layout.addWidget(self.demo_banner)
        layout.addLayout(tiles)
        layout.addLayout(body, 1)
        self.banner = InfoBanner(HONESTY)
        layout.addWidget(self.banner)

    def _reflow_tiles(self, cols: int) -> None:
        """Five KPI tiles in one row, or two rows (3 + 2) when the view is narrow."""
        if cols == self._tile_cols:
            return
        self._tile_cols = cols
        for i, t in enumerate((self.tile_open, self.tile_reviewed, self.tile_ai, self.tile_scan, self.tile_fresh)):
            self.tiles.removeWidget(t)
            self.tiles.addWidget(t, i // cols, i % cols)
        for c in range(5):
            self.tiles.setColumnStretch(c, 1 if c < cols else 0)

    def resizeEvent(self, e) -> None:
        self._reflow_tiles(5 if e.size().width() >= 1300 else 3)
        super().resizeEvent(e)

    def refresh(self) -> None:
        self.demo_banner.setVisible(self.demo)
        target = int(getattr(self.ctx.settings, "review_target", 20) or 20)
        self.load(home_snapshot, self.demo, target, on_result=self._loaded)

    # ── render ───────────────────────────────────────────────────────────────
    def _loaded(self, snap: dict) -> None:
        now = _ist_now()
        from desktop.widgets.status_bar import session_state
        session = {"OPEN": "NSE open", "PRE-OPEN": "NSE pre-open", "CLOSED": "NSE closed"}[session_state(now)[0]]
        reg = snap["regime"] if "error" not in snap["regime"] else {}
        self.headline.setText(f"{now:%A, %d %b %Y} · {session} · Market regime: "
                              f"{reg.get('regime') if reg.get('regime') is not None else '— (no daily cycle yet)'}")
        # open alerts
        sev = snap["by_sev"]
        self.tile_open.set(snap["open"], "open", " · ".join(f"{n} {s}" for s, n in sev.items() if n) or "none open")
        self.sev_mix.set_counts(sev)
        det = snap["detected"]
        if "error" not in det:
            self.tile_open.set_delta(det["today"], suffix=" new today")
            self.tile_open.set_spark(det["spark"])
        # reviewed today / target
        rv = snap["reviews"]
        if "error" in rv:
            self.tile_reviewed.set("—", "", "unavailable")
        else:
            self.tile_reviewed.set(rv["today"], f"/ {rv['target']}", f"{rv['total']} verdicts in total")
            self.reviewed_bar.setRange(0, rv["target"])
            self.reviewed_bar.setValue(min(rv["today"], rv["target"]))
            self.tile_reviewed.set_delta(rv["today"] - rv["yesterday"])
            self.tile_reviewed.set_spark(rv["spark"])
        # AI readiness (gold)
        ai = snap["ai"]
        self._ai_bars(ai)
        if "error" in ai:
            self.tile_ai.set("—", "", "AI state unavailable")
        else:
            self.tile_ai.set(ai["active"], f"of {ai['patterns']} patterns active",
                             f"learned from {ai['learned']} verdicts · KB v{ai['kb_version']}"
                             + (" · trained on synthetic/demo verdicts" if ai["learned_demo"] else ""))
            self.ai_ring.set_fraction(ai["active"] / ai["patterns"] if ai["patterns"] else 0,
                                      f"{ai['active']} / {ai['patterns']}")
        # last scan
        last = snap["scan_status"]
        if last.get("started_at"):
            from desktop.widgets.status_bar import describe_scan
            text = describe_scan(last)
            self.tile_scan.set(text[11:16], "IST", text[text.index("(") + 1:-1] + f" · {last.get('symbols_scanned', 0)} symbols")
        else:
            self.tile_scan.set("none", "", "No scan yet — Scan now, or start the scheduler.")
        # data freshness
        fr = snap["freshness"]
        if "error" in fr or not fr.get("last_day"):
            self.tile_fresh.set("none", "", "No end-of-day files in the market data folder (Settings → Market data).")
        else:
            gate = {"ok": "quality gate ok", "failed": "quality gate FAILED"}.get(fr["gate"], "gate not run")
            from datetime import date as _d
            last = _d.fromisoformat(fr["last_day"])
            self.tile_fresh.set(f"{last:%d %b}", f"{last:%Y}", f"{fr['days']} trading days stored · {gate}")
        # focus + review button
        fc = snap["focus"]
        pending = fc.get("pending") if "error" not in fc else None
        self.review_button.setText(f"Start review ({pending})" if pending is not None else "Start review")
        self._focus(fc.get("cases") or [] if "error" not in fc else [])
        self.chart.set_runs(snap["scan_runs"])

    def _focus(self, cases: list) -> None:
        while self.focus_list.count():
            w = self.focus_list.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.focus_cards = [FocusCard(c, self.ctx.show_alert) for c in cases]
        for c in self.focus_cards:
            self.focus_list.addWidget(c)
        self.focus_empty.setVisible(not cases)
        self.focus_scroll.setVisible(bool(cases))

    def _ai_bars(self, ai: dict) -> None:
        while self.ai_rows.count():
            item = self.ai_rows.takeAt(0)
            lay = item.layout()
            if lay:
                while lay.count():
                    w = lay.takeAt(0).widget()
                    if w:
                        w.deleteLater()
        bars = [] if "error" in ai else [(p, n) for p, n in ai["bars"]]
        self.ai_empty.setVisible(not bars)
        for pattern, n in bars:
            row = QHBoxLayout()
            name = QLabel(pattern.replace("_", " "))
            name.setMinimumWidth(130)
            row.addWidget(name)
            row.addWidget(progress_bar(n, ai["need"], ai=True), 1)
            cnt = QLabel(f"{n} / {ai['need']}")
            cnt.setObjectName("mono")
            row.addWidget(cnt)
            if pattern in ai.get("active_set", []):
                row.addWidget(ai_chip("active"))
            self.ai_rows.addLayout(row)

    # ── called by the main window ────────────────────────────────────────────
    def set_fyers(self, fyers: dict) -> None:
        import os
        upstox_chosen = os.environ.get("NIRIKSHAK_DATA_PROVIDER") == "upstox" and os.environ.get("UPSTOX_ANALYTICS_TOKEN")
        self.scan_button.setToolTip("Scan the first watchlist symbols now." if fyers.get("token_valid") or upstox_chosen
                                    else "Needs a Fyers session — log in with the Fyers chip in the top bar, "
                                         "or choose Upstox in Settings.")

    def set_scan_running(self, running: bool, wait_s: int = 0) -> None:
        self.scan_button.setEnabled(not running and not wait_s)
        self.scan_button.setText("⏳ Scanning…" if running else f"Scan again in {wait_s} s" if wait_s else "▶ Scan now")

    def set_scan_result(self, result: dict) -> None:
        self.scan_status.setText(scan_summary(result))
        self.results_model.set_rows(scan_result_rows(result))
        self.results.setVisible(self.results_model.rowCount() > 0)
