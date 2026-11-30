"""
Home (command center): stat tiles, Fyers session, Scan now + results,
priority alerts, scan-run history chart, highest-scoring instruments, and a
second tile row for the learning side: review queue, Nirikshak AI state, the
daily cycle, market-data freshness and near-misses (each tile opens its screen).

Dropped from the HTML on purpose (fabricated numbers): "Quantified Retail
Harm at Risk" (was 0.25 Cr per high/critical alert) and the "SHA-256 sealed /
evidentiary standards for prosecution" architecture note.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from app.services import alerts_service, instruments_service, scan_service, system_service
from desktop.views.base import BaseView
from desktop.views.watchlist import RESULT_COLUMNS, scan_result_rows, scan_summary
from desktop.widgets.common import Banner, ScanRunChart, StatTile, make_table

PRIORITY_COLUMNS = [
    ("instrument_symbol", "Scrip", "text"),
    ("pattern_type", "Pattern", "text"),
    ("severity", "Severity", "severity"),
    ("score", "Rule Score", "float3"),
    ("status", "Status", "text"),
    ("event_date", "Event date", "text"),
]
HEAT_COLUMNS = [
    ("symbol", "Symbol", "text"),
    ("instrument_type", "Type", "text"),
    ("anomaly_score", "Latest Rule Score", "float3"),
    ("severity", "Severity", "severity"),
    ("pattern", "Pattern", "text"),
    ("event_date", "Event date", "text"),
]
OPEN = ("open", "investigating")


def home_snapshot(db, include_demo: bool) -> dict:
    """Everything Home shows, in one worker call (plain dicts only)."""
    alerts = alerts_service.list_alerts(db, page_size=500, include_demo=include_demo)["items"]
    det = system_service.detector_status()
    return {
        "alerts": alerts,
        "instrument_count": len(instruments_service.list_instruments(db)),
        "scan_status": scan_service.scan_status(db),
        "scan_runs": scan_service.scan_runs(db, 30)["runs"],
        "heatmap": scan_service.heatmap(db)["instruments"][:24],
        "detectors": {k: det[k] for k in ("total_detectors", "active_detectors", "live_detectors", "eod_detectors", "inactive_detectors")},
        **_learning(db, include_demo),
    }


def _safe(fn):
    """One dashboard section; a failure (no market data, no AI tables yet…) shows '—', never breaks Home."""
    try:
        return fn()
    except Exception as e:      # noqa: BLE001
        return {"error": str(e)[:200]}


def _learning(db, include_demo: bool) -> dict:
    from app.db.models import Alert, DetectorCandidate, Verdict

    def review():
        done = {r[0] for r in db.query(Verdict.alert_id).distinct()}
        q = db.query(Alert.id).filter(Alert.status.in_(OPEN))
        if not include_demo:                 # same rule as the open-alerts tile
            q = q.filter(Alert.source != "synthetic_demo")
        ids = [r[0] for r in q.all()]
        return {"to_review": sum(1 for i in ids if i not in done), "verdicts": db.query(Verdict).count()}

    def ai():
        from app.services import ai_service
        st = ai_service.status(db)
        return {"learned": st["learned"], "learned_demo": st["learned_demo"], "kb_version": st["kb_version"],
                "active": sum(1 for p in st["patterns"].values() if p["active"]), "patterns": len(st["patterns"]),
                "frozen": st["frozen"], "safety_rollback": bool(st.get("safety_rollback"))}

    def daily():
        from app.services.daily_service import latest_briefing
        b = latest_briefing() or {}
        return {"day": b.get("day"), "decision": b.get("decision"), "cases": len(b.get("cases") or []),
                "quality": b.get("data_quality")}

    def market():
        from app.platform.profile import get_platform
        days = get_platform().market_store.dates("cm_bhavcopy")
        return {"last_day": days[-1].isoformat() if days else None, "days": len(days)}

    def near():
        return {"unreviewed": db.query(DetectorCandidate).filter(DetectorCandidate.review_label.is_(None)).count()}

    return {"review": _safe(review), "ai": _safe(ai), "daily": _safe(daily), "market": _safe(market),
            "near": _safe(near)}


def _panel(title: str, body, hint: str = "") -> QFrame:
    """A titled card around a table or chart."""
    frame = QFrame()
    frame.setObjectName("panel")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(12, 10, 12, 12)
    lay.setSpacing(6)
    head = QHBoxLayout()
    t = QLabel(title)
    t.setObjectName("panelTitle")
    head.addWidget(t)
    head.addStretch(1)
    if hint:
        h = QLabel(hint)
        h.setObjectName("panelHint")
        head.addWidget(h)
    lay.addLayout(head)
    lay.addWidget(body, 1)
    return frame


def _section(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("sectionTitle")
    return lab


def _sample(row, key):
    return "SAMPLE DATA" if key == "instrument_symbol" and row.get("is_sample_data") else None


class HomeView(BaseView):
    key = "home"
    auto_refresh = True

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("Home")
        title.setObjectName("viewTitle")
        subtitle = QLabel("Surveillance overview — detection, review backlog, learning and data at a glance")
        subtitle.setObjectName("viewSubtitle")

        self.tile_open = StatTile("Open alerts")
        self.tile_scan = StatTile("Last scan")
        self.tile_det = StatTile("Detectors on live data")
        self.tile_inst = StatTile("Monitored instruments")
        self.tile_fp = StatTile("False-positive rate")
        self.tile_fp.set("Not measured", "No empirical measurement — all thresholds are UNVALIDATED_HEURISTIC.")
        go = self.ctx.go_to
        self.tile_review = StatTile("Review queue").on_click(lambda: go("review"), "Open the Review Queue")
        self.tile_ai = StatTile("Nirikshak AI").on_click(lambda: go("aihealth"), "Open AI Health")
        self.tile_daily = StatTile("Daily cycle").on_click(lambda: go("briefing"), "Open the Daily Briefing")
        self.tile_market = StatTile("Market data (EOD)").on_click(lambda: go("sources"), "Open Sources")
        self.tile_near = StatTile("Near-misses to review").on_click(lambda: go("nearmiss"), "Open the near-miss sampler")
        self.tile_open.on_click(lambda: go("alerts"), "Open Alerts")
        tiles = QGridLayout()
        tiles.setHorizontalSpacing(10)
        tiles.setVerticalSpacing(6)
        tiles.addWidget(_section("Detection"), 0, 0, 1, 5)
        for i, t in enumerate((self.tile_open, self.tile_scan, self.tile_det, self.tile_inst, self.tile_fp)):
            tiles.addWidget(t, 1, i)
        tiles.addWidget(_section("Learning & data"), 2, 0, 1, 5)
        for i, t in enumerate((self.tile_review, self.tile_ai, self.tile_daily, self.tile_market, self.tile_near)):
            tiles.addWidget(t, 3, i)
        for i in range(5):
            tiles.setColumnStretch(i, 1)

        self.fyers_label = QLabel("Fyers: …")
        self.fyers_label.setObjectName("pill")
        self.fyers_login = QPushButton("Login to Fyers…")
        self.fyers_login.clicked.connect(self.ctx.open_fyers_login)
        self.scan_button = QPushButton("▶ Scan now")
        self.scan_button.setObjectName("primary")
        self.scan_button.clicked.connect(self.ctx.scan_now)
        self.scan_status = QLabel("Not scanned in this session.")
        self.scan_status.setObjectName("panelHint")
        heading = QVBoxLayout()
        heading.setSpacing(0)
        heading.addWidget(title)
        heading.addWidget(subtitle)
        bar = QHBoxLayout()
        bar.addLayout(heading)
        bar.addStretch(1)
        for wdg in (self.fyers_label, self.fyers_login, self.scan_status, self.scan_button):
            bar.addWidget(wdg, 0, Qt.AlignVCenter)
            if wdg is self.fyers_login:
                bar.addSpacing(12)

        self.results, self.results_model, _ = make_table(RESULT_COLUMNS)
        self.priority, self.priority_model, _ = make_table(PRIORITY_COLUMNS, decorate=_sample)
        self.priority.doubleClicked.connect(self._open_alert)
        self.chart = ScanRunChart()
        self.heat, self.heat_model, _ = make_table(HEAT_COLUMNS)
        self.demo_banner = Banner("DEMO mode: synthetic sample data is included and labelled SAMPLE DATA.",
                                  kind="sample")

        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(_panel("Priority alerts", self.priority, "critical · high · medium — double-click to open"), 3)
        top.addWidget(_panel("Scan-run history", self.chart, "last 30 runs"), 2)
        self.results_panel = _panel("Live detection results", self.results, "this session")
        self.results_panel.setVisible(False)          # shown once a scan in this session returns results
        bottom = QHBoxLayout()
        bottom.setSpacing(10)
        bottom.addWidget(_panel("Highest-scoring instruments", self.heat, "latest alert per instrument"), 3)
        bottom.addWidget(self.results_panel, 2)
        grid = QVBoxLayout()
        grid.setSpacing(10)
        grid.addLayout(top, 3)
        grid.addLayout(bottom, 2)

        self.tables = [("Priority alerts", self.priority), ("Scan results", self.results),
                       ("Highest-scoring instruments", self.heat)]

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 12)
        layout.setSpacing(10)
        layout.addLayout(bar)
        layout.addWidget(self.demo_banner)
        layout.addLayout(tiles)
        layout.addLayout(grid, 1)
        layout.addWidget(Banner(
            "Every alert is a statistical outlier for analyst review — not a finding of manipulation "
            "and not a legal or regulatory determination."))

    def refresh(self) -> None:
        self.demo_banner.setVisible(self.demo)
        self.load(home_snapshot, self.demo, on_result=self._loaded)

    def _loaded(self, snap: dict) -> None:
        alerts = snap["alerts"]
        open_alerts = [a for a in alerts if a["status"] in OPEN]
        by_sev = {s: sum(1 for a in open_alerts if a["severity"] == s) for s in ("critical", "high", "medium", "low")}
        self.tile_open.set(
            len(open_alerts),
            " · ".join(f"{n} {s}" for s, n in by_sev.items()),
            "#f85149" if by_sev["critical"] else None,
        )
        self.tile_open.set_accent("red" if by_sev["critical"] else "amber" if open_alerts else "green")
        last = snap["scan_status"]
        if last.get("started_at"):
            self.tile_scan.set(last.get("status", "—"),
                               f"{(last.get('finished_at') or last['started_at'])[:19].replace('T', ' ')} UTC · "
                               f"{last.get('symbols_scanned', 0)} symbols · {last.get('mode')}")
        else:
            self.tile_scan.set("none", "No scan has been run yet.")
        self.tile_scan.set_accent("green" if last.get("status") == "ok" else "amber" if last.get("started_at") else None)
        d = snap["detectors"]
        self.tile_det.set(f"{d['active_detectors']} of {d['total_detectors']}",
                          f"{d.get('live_detectors', 0)} live, {d.get('eod_detectors', 0)} end of day; "
                          f"{d['inactive_detectors']} synthetic only (need market-wide order/account data)")
        self.tile_inst.set(snap["instrument_count"], "instruments in the database")
        self.tile_det.set_accent("blue")
        self.tile_inst.set_accent("blue")
        self.tile_fp.set_accent("amber")

        priority = [a for a in alerts if a["severity"] in ("critical", "high", "medium")][:10]
        self.priority_model.set_rows(priority)
        self.chart.set_runs(snap["scan_runs"])
        self.heat_model.set_rows(snap["heatmap"])
        self._learning(snap)

    def _learning(self, snap: dict) -> None:
        def dash(tile, part) -> bool:
            if "error" in part:
                tile.set("—", "unavailable: " + part["error"])
                return True
            return False

        r = snap["review"]
        if not dash(self.tile_review, r):
            self.tile_review.set(r["to_review"], f"open alerts without a verdict · {r['verdicts']} verdicts so far",
                                 "#e3b341" if r["to_review"] else None)
            self.tile_review.set_accent("amber" if r["to_review"] else "green")
        a = snap["ai"]
        if not dash(self.tile_ai, a):
            sub = (f"learned from {a['learned']} verdicts · {a['active']} of {a['patterns']} patterns active · "
                   f"KB v{a['kb_version']}")
            if a["learned_demo"]:
                sub += " · trained on synthetic/demo verdicts"
            if a["safety_rollback"] or any(a["frozen"].values()):
                sub += " · FROZEN / rolled back — see AI Health"
            self.tile_ai.set("active" if a["active"] else "not yet trained", sub,
                             "#e3b341" if a["learned_demo"] or a["safety_rollback"] else None)
            warn = a["learned_demo"] or a["safety_rollback"] or any(a["frozen"].values())
            self.tile_ai.set_accent("amber" if warn else "green" if a["active"] else None)
        d = snap["daily"]
        if not dash(self.tile_daily, d):
            if d["day"]:
                self.tile_daily.set(d["day"], f"challenger {d['decision']} · {d['cases']} cases · "
                                              f"data quality {d['quality']}")
                self.tile_daily.set_accent("green" if d["decision"] == "promoted" else "amber")
            else:
                self.tile_daily.set("not run", "No daily cycle yet — Daily Briefing → Run daily cycle.")
                self.tile_daily.set_accent(None)
        m = snap["market"]
        if not dash(self.tile_market, m):
            self.tile_market.set(m["last_day"] or "none",
                                 f"{m['days']} trading days of public NSE files" if m["days"]
                                 else "No end-of-day files in the market data folder (Settings).")
            self.tile_market.set_accent("green" if m["days"] else "amber")
        n = snap["near"]
        if not dash(self.tile_near, n):
            self.tile_near.set(n["unreviewed"], "checks that almost fired — reviewing them lets thresholds loosen")
            self.tile_near.set_accent("amber" if n["unreviewed"] else None)

    def set_fyers(self, fyers: dict) -> None:
        ok = bool(fyers.get("token_valid"))
        self.fyers_label.setText("● Fyers: active today" if ok else "● Fyers: not logged in")
        self.fyers_label.setProperty("state", "ok" if ok else "off")
        self.fyers_label.style().unpolish(self.fyers_label)
        self.fyers_label.style().polish(self.fyers_label)
        self.fyers_login.setText("Re-authenticate…" if ok else "Login to Fyers…")

    def set_scan_running(self, running: bool) -> None:
        self.scan_button.setEnabled(not running)
        self.scan_button.setText("⏳ Scanning…" if running else "▶ Scan now")

    def set_scan_result(self, result: dict) -> None:
        self.scan_status.setText(scan_summary(result))
        self.results_model.set_rows(scan_result_rows(result))
        self.results_panel.setVisible(True)

    def _open_alert(self, index) -> None:
        row = self.priority_model.row(self.priority.model().mapToSource(index).row())
        self.ctx.show_alert(row["id"])
