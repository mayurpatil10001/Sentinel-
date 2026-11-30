"""
Home (command center): stat tiles, Fyers session, Scan now + results,
priority alerts, scan-run history chart, highest-scoring instruments.

Dropped from the HTML on purpose (fabricated numbers): "Quantified Retail
Harm at Risk" (was 0.25 Cr per high/critical alert) and the "SHA-256 sealed /
evidentiary standards for prosecution" architecture note.
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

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
    }


def _sample(row, key):
    return "SAMPLE DATA" if key == "instrument_symbol" and row.get("is_sample_data") else None


class HomeView(BaseView):
    key = "home"
    auto_refresh = True

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("Home")
        title.setObjectName("viewTitle")

        self.tile_open = StatTile("Open alerts")
        self.tile_scan = StatTile("Last scan")
        self.tile_det = StatTile("Detectors on live data")
        self.tile_inst = StatTile("Monitored instruments")
        self.tile_fp = StatTile("False-positive rate")
        self.tile_fp.set("Not measured", "No empirical measurement — all thresholds are UNVALIDATED_HEURISTIC.")
        tiles = QGridLayout()
        for i, t in enumerate((self.tile_open, self.tile_scan, self.tile_det, self.tile_inst, self.tile_fp)):
            tiles.addWidget(t, 0, i)

        self.fyers_label = QLabel("Fyers: …")
        self.fyers_login = QPushButton("Login to Fyers…")
        self.fyers_login.clicked.connect(self.ctx.open_fyers_login)
        self.scan_button = QPushButton("▶ Scan now")
        self.scan_button.clicked.connect(self.ctx.scan_now)
        self.scan_status = QLabel("Not scanned in this session.")
        bar = QHBoxLayout()
        bar.addWidget(self.fyers_label)
        bar.addWidget(self.fyers_login)
        bar.addStretch(1)
        bar.addWidget(self.scan_status)
        bar.addWidget(self.scan_button)

        self.results, self.results_model, _ = make_table(RESULT_COLUMNS)
        self.priority, self.priority_model, _ = make_table(PRIORITY_COLUMNS, decorate=_sample)
        self.priority.doubleClicked.connect(self._open_alert)
        self.chart = ScanRunChart()
        self.heat, self.heat_model, _ = make_table(HEAT_COLUMNS)
        self.demo_banner = Banner("DEMO mode: synthetic sample data is included and labelled SAMPLE DATA.",
                                  kind="sample")

        grid = QGridLayout()
        grid.addWidget(QLabel("Priority alerts (critical / high / medium) — double-click to open"), 0, 0)
        grid.addWidget(QLabel("Scan-run history"), 0, 1)
        grid.addWidget(self.priority, 1, 0)
        grid.addWidget(self.chart, 1, 1)
        grid.addWidget(QLabel("Live detection results (this session)"), 2, 0)
        grid.addWidget(QLabel("Highest-scoring instruments (latest alert)"), 2, 1)
        grid.addWidget(self.results, 3, 0)
        grid.addWidget(self.heat, 3, 1)

        self.tables = [("Priority alerts", self.priority), ("Scan results", self.results),
                       ("Highest-scoring instruments", self.heat)]

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(self.demo_banner)
        layout.addLayout(tiles)
        layout.addLayout(bar)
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
        last = snap["scan_status"]
        if last.get("started_at"):
            self.tile_scan.set(last.get("status", "—"),
                               f"{(last.get('finished_at') or last['started_at'])[:19].replace('T', ' ')} UTC · "
                               f"{last.get('symbols_scanned', 0)} symbols · {last.get('mode')}")
        else:
            self.tile_scan.set("none", "No scan has been run yet.")
        d = snap["detectors"]
        self.tile_det.set(f"{d['active_detectors']} of {d['total_detectors']}",
                          f"{d.get('live_detectors', 0)} live, {d.get('eod_detectors', 0)} end of day; "
                          f"{d['inactive_detectors']} synthetic only (need market-wide order/account data)")
        self.tile_inst.set(snap["instrument_count"], "instruments in the database")

        priority = [a for a in alerts if a["severity"] in ("critical", "high", "medium")][:10]
        self.priority_model.set_rows(priority)
        self.chart.set_runs(snap["scan_runs"])
        self.heat_model.set_rows(snap["heatmap"])

    def set_fyers(self, fyers: dict) -> None:
        ok = bool(fyers.get("token_valid"))
        self.fyers_label.setText("Fyers session: active today" if ok else "Fyers session: not logged in")
        self.fyers_login.setText("Re-authenticate…" if ok else "Login to Fyers…")

    def set_scan_running(self, running: bool) -> None:
        self.scan_button.setEnabled(not running)
        self.scan_button.setText("⏳ Scanning…" if running else "▶ Scan now")

    def set_scan_result(self, result: dict) -> None:
        self.scan_status.setText(scan_summary(result))
        self.results_model.set_rows(scan_result_rows(result))

    def _open_alert(self, index) -> None:
        row = self.priority_model.row(self.priority.model().mapToSource(index).row())
        self.ctx.show_alert(row["id"])
