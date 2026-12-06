"""Main window: grouped sidebar + top bar (title, search, chips) + stacked views, menus, slim status bar."""
import logging
from typing import Any, Callable, Optional

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLineEdit, QMainWindow, QMessageBox, QStackedWidget, QVBoxLayout, QWidget,
)

from desktop import theme
from desktop.settings import Settings, save_settings
from desktop.views import GROUPS, ICONS, VIEWS, StubView
from desktop.widgets.components import fade_in
from desktop.widgets.shell import CommandPalette, Sidebar, TopBar
from desktop.widgets.status_bar import AppStatusBar
from desktop.workers import run_async

logger = logging.getLogger(__name__)

STATUS_REFRESH_MS = 10_000
DATA_REFRESH_MS = 30_000

ABOUT_TEXT = (
    "NIRIKSHAK — market anomaly surveillance research prototype for Indian markets.\n\n"
    "It flags statistical outliers for analyst review. An alert is not a finding "
    "of manipulation and nothing here is a legal or regulatory determination."
)

LIMITATIONS_TEXT = (
    "• All detection thresholds are UNVALIDATED_HEURISTIC.\n"
    "• Live data covers derivatives detectors (OI, option pinning, basis) via Fyers.\n"
    "• Spoofing, circular-trading and coordinated-pump detectors need market-wide "
    "order/account data that no broker API provides; they run on synthetic data only.\n"
    "• Scoring is rule-only today: there is no machine-learning model.\n"
    "• Nothing is ever filed with SEBI automatically; SAR output is a draft."
)


def _default_start(interval: int):
    from app.scheduler import start_scheduler
    start_scheduler(interval_minutes=interval)


def _default_stop():
    from app.scheduler import stop_scheduler
    stop_scheduler()


def search_target(db, query: str, include_demo: bool) -> dict:
    """Instrument by symbol first, then an alert by symbol / ID / pattern; else 'none'."""
    from app.services import alerts_service, instruments_service

    q = query.lower()
    insts = instruments_service.list_instruments(db)
    inst = (next((i for i in insts if i.symbol.lower() == q), None)
            or next((i for i in insts if q in i.symbol.lower()), None))
    if inst:
        return {"kind": "instrument", "id": inst.id, "query": query}
    alerts = alerts_service.list_alerts(db, page_size=500, include_demo=include_demo)["items"]
    hit = next((a for a in alerts if q in a["instrument_symbol"].lower() or q in a["id"].lower()
                or q in a["pattern_type"].lower()), None)
    if hit:
        return {"kind": "alert", "id": hit["id"], "query": query}
    return {"kind": "none", "id": None, "query": query}


def _real_views() -> dict:
    from desktop.views.alerts import AlertsView
    from desktop.views.backtest import BacktestView
    from desktop.views.detectors import DetectorsView
    from desktop.views.home import HomeView
    from desktop.views.instruments import InstrumentsView
    from desktop.views.briefing import BriefingView, ModelLabView
    from desktop.views.fingerprints import FingerprintView
    from desktop.views.forecast import ForecastView
    from desktop.views.network import NetworkView
    from desktop.views.normality import NormalityView
    from desktop.views.sources import AuditView, SourcesView
    from desktop.views.system import SystemView
    from desktop.views.watchlist import WatchlistView
    from desktop.views.ai import (AiHealthView, AiKnowledgeView, EmergingPatternsView, NearMissView,
                                  ReviewQueueView, SebiImportView, ThresholdProposalsView)
    return {
        "review": ReviewQueueView, "nearmiss": NearMissView, "sebi": SebiImportView, "aiknowledge": AiKnowledgeView,
        "thresholds": ThresholdProposalsView, "aihealth": AiHealthView, "emerging": EmergingPatternsView,
        "home": HomeView, "alerts": AlertsView, "watchlist": WatchlistView,
        "instruments": InstrumentsView, "detectors": DetectorsView, "backtest": BacktestView,
        "sources": SourcesView, "audit": AuditView, "system": SystemView, "normality": NormalityView,
        "network": NetworkView, "fingerprints": FingerprintView, "forecast": ForecastView, "briefing": BriefingView, "modellab": ModelLabView,
    }


def _default_status():
    from desktop.status import collect_status
    return collect_status()


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: Settings,
        status_fn: Callable[[], dict] = _default_status,
        start_fn: Callable[[int], Any] = _default_start,
        stop_fn: Callable[[], Any] = _default_stop,
        settings_path=None,
    ):
        super().__init__()
        self.settings = settings
        self._status_fn, self._start_fn, self._stop_fn = status_fn, start_fn, stop_fn
        self._settings_path = settings_path
        self._closing = False

        self.setWindowTitle("NIRIKSHAK — Market Anomaly Surveillance")
        self.resize(1366, 820)
        theme.reduce_motion = bool(getattr(settings, "reduce_motion", False))

        self.sidebar = Sidebar(VIEWS, GROUPS, ICONS)
        self.nav = self.sidebar.nav
        self.stack = QStackedWidget()
        self.views = {}
        self._build_views()
        self.nav.currentRowChanged.connect(self._switch_view)

        self.search = QLineEdit()
        self.search.setObjectName("masterSearch")
        self.search.setPlaceholderText("Search  /     ·     Ctrl+K commands")
        self.search.returnPressed.connect(self.master_search)
        QShortcut(QKeySequence("/"), self, activated=self.search.setFocus)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.open_palette)
        QShortcut(QKeySequence("Ctrl+B"), self, activated=self.sidebar.toggle)

        self.status = AppStatusBar(self)
        self.setStatusBar(self.status)
        self.topbar = TopBar(self.search, self.status.chips())

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(self.topbar)
        rl.addWidget(self.stack, 1)
        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.sidebar)
        layout.addWidget(right, 1)
        self.setCentralWidget(central)
        self.status.set_mode(settings.mode)
        self.status.scheduler_button.toggled.connect(self._toggle_scheduler)
        self.status.fyers_button.clicked.connect(self.open_fyers_login)
        self.status.presentation_button.toggled.connect(self.set_presentation)
        QShortcut(QKeySequence("Ctrl+Shift+P"), self, activated=self.status.presentation_button.toggle)
        self._build_menus()
        self.nav.setCurrentRow(0)

        self._scanning, self._scan_wait = False, 0       # "Scan now": running / seconds until the next one
        self._scan_timer = QTimer(self)
        self._scan_timer.timeout.connect(self._scan_tick)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_status)
        self._timer.start(STATUS_REFRESH_MS)
        self.refresh_status()

        self._clock = QTimer(self)  # IST clock + session state (no I/O)
        self._clock.timeout.connect(self.status.tick)
        self._clock.start(1000)
        self.status.tick()

        # Like the HTML 30 s refresh: re-load the visible screen if it opts in.
        self._data_timer = QTimer(self)
        self._data_timer.timeout.connect(self._auto_refresh)
        self._data_timer.start(DATA_REFRESH_MS)

    def _build_views(self) -> None:
        real = _real_views()
        for key, title, description in VIEWS:
            self.views[key] = real[key](self) if key in real else StubView(key, title, description)
            self.stack.addWidget(self.views[key])

    # ── presentation mode ────────────────────────────────────────────────────
    def set_presentation(self, on: bool) -> None:
        """Replace names with tokens everywhere. All screens are built again, so no loaded name stays behind."""
        from app.services import presentation_service
        presentation_service.active, presentation_service.own_names = on, (self.settings.reviewer_name,)
        row = self.nav.currentRow()
        self.nav.blockSignals(True)
        while self.stack.count():
            view = self.stack.widget(0)
            self.stack.removeWidget(view)
            view.deleteLater()
        self._build_views()
        self.nav.blockSignals(False)
        self._switch_view(row)
        self.refresh_status()

    # ── menus ────────────────────────────────────────────────────────────────
    def _build_menus(self):
        file_menu = self.menuBar().addMenu("&File")
        self.export_action = file_menu.addAction("Export table as CSV…", self.export_current)
        self.export_action.setShortcut("Ctrl+E")
        self.export_names_action = file_menu.addAction("Export table with real names (recorded)…", lambda: self.export_current(True))
        file_menu.addAction("Settings…", self.open_settings)
        file_menu.addSeparator()
        file_menu.addAction("Quit", self.close)

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("About", lambda: QMessageBox.about(self, "About NIRIKSHAK", ABOUT_TEXT))
        help_menu.addAction("Limitations", lambda: QMessageBox.information(self, "Limitations", LIMITATIONS_TEXT))

    # ── background work ──────────────────────────────────────────────────────
    def run_task(self, fn: Callable[[], Any], on_result: Optional[Callable[[Any], None]] = None):
        """Run fn in a worker thread; errors show a dialog instead of crashing."""
        return run_async(fn, on_result=on_result, on_error=self.show_error, owner=self)

    def show_error(self, message: str, details: str = "") -> None:
        if details:
            logger.error("Background task failed: %s\n%s", message, details)
        if not self._closing:                            # a dialog on a window being destroyed crashes Qt
            QMessageBox.critical(self, "Something went wrong", message)

    def refresh_status(self):
        self.run_task(self._status_fn, self._status_loaded)

    def _status_loaded(self, st: dict) -> None:
        self.status.update_status(st)
        newest = st.get("newest_serious_alert")
        # The first poll only sets the baseline: alerts that existed before the app opened stay quiet.
        if getattr(self, "_seen_serious", "unset") not in ("unset", newest) and newest and self.settings.alert_sound:
            self.play_alert_sound()
        self._seen_serious = newest
        self.sidebar.set_badge("alerts", st.get("open_alerts"), critical=bool(st.get("critical_open")))
        self.sidebar.set_badge("review", st.get("review_pending"))
        self.nav.viewport().update()
        home = self.views.get("home")
        if hasattr(home, "set_fyers"):
            home.set_fyers(st.get("fyers") or {})

    def play_alert_sound(self) -> None:
        QApplication.beep()  # system alert sound; no QtMultimedia in PySide6-Essentials

    # ── navigation ───────────────────────────────────────────────────────────
    def _switch_view(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        view = self.stack.widget(index)
        self.topbar.set_page(VIEWS[index][1], getattr(view, "crumb", ""))
        fade_in(view)
        if hasattr(view, "refresh"):
            view.refresh()
        for action in (self.export_action, self.export_names_action):
            action.setEnabled(bool(getattr(view, "tables", None)))

    # ── export ───────────────────────────────────────────────────────────────
    def choose_table(self, tables):
        """Which table to export when a screen has several. Returns (label, view) or None."""
        if len(tables) == 1:
            return tables[0]
        from PySide6.QtWidgets import QInputDialog
        label, ok = QInputDialog.getItem(self, "Export table", "Table:", [t[0] for t in tables], 0, False)
        return next((t for t in tables if t[0] == label), None) if ok else None

    def choose_export_path(self, default_name: str):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", default_name, "CSV (*.csv)")
        return path or None

    def export_current(self, real_names: bool = False) -> None:
        """Names become tokens, unless real names are asked for: that is recorded in the Audit screen."""
        from desktop.export import table_rows, write_csv
        from desktop.workers import with_session

        view = self.stack.currentWidget()
        tables = getattr(view, "tables", None)
        if not tables:
            return
        chosen = self.choose_table(tables)
        if not chosen:
            return
        label, table = chosen
        path = self.choose_export_path(f"nirikshak_{getattr(view, 'key', 'table')}_{label.lower().replace(' ', '_')}.csv")
        if path:
            headers, rows = table_rows(table)
            self.run_task(with_session(write_csv, headers, rows, path, label, self.settings.reviewer_name, real_names),
                          lambda n: self.status.showMessage(f"Exported {n} rows to {path}", 10_000))

    def _auto_refresh(self) -> None:
        view = self.stack.currentWidget()
        if getattr(view, "auto_refresh", False) and self.isVisible():
            view.refresh()

    # ── master search (the HTML search box; focus with /) ────────────────────
    def master_search(self) -> None:
        q = self.search.text().strip()
        if not q:
            return
        from desktop.workers import with_session
        self.run_task(with_session(search_target, q, self.settings.mode == "demo"), self._search_result)

    def _search_result(self, hit: dict) -> None:
        if hit["kind"] == "instrument":
            inst = self.views["instruments"]
            inst.pending_select = hit["id"]
            if self.stack.currentWidget() is inst:
                inst.refresh()
            else:
                self.go_to("instruments")
        elif hit["kind"] == "alert":
            self.show_alert(hit["id"])
        else:
            self.go_to("alerts")
            self.views["alerts"].search.setText(hit["query"])

    def go_to(self, key: str) -> None:
        self.nav.setCurrentRow([k for k, _, _ in VIEWS].index(key))

    def set_crumb(self, view, crumb: str) -> None:
        """Breadcrumb for detail views (e.g. 'Alerts › RELIANCE · volume spike')."""
        view.crumb = crumb
        if self.stack.currentWidget() is view:
            self.topbar.set_page(VIEWS[self.stack.currentIndex()][1], crumb)

    # ── command palette (Ctrl+K) ─────────────────────────────────────────────
    def palette_commands(self) -> list:
        cmds = [(f"Go to {title}", "screen", (lambda k=key: self.go_to(k))) for key, title, _ in VIEWS]
        briefing = self.views.get("briefing")
        cmds += [
            ("Scan now", "action", self.scan_now),
            ("Run daily cycle", "action", lambda: (self.go_to("briefing"),
                                                   getattr(briefing, "run_cycle", lambda: None)())),
            ("Start scheduler", "action", lambda: self.set_scheduler(True)),
            ("Stop scheduler", "action", lambda: self.set_scheduler(False)),
            ("Start review", "action", lambda: self.go_to("review")),
            ("Toggle sidebar", "action", self.sidebar.toggle),
            ("Settings…", "action", self.open_settings),
        ]
        return cmds

    def open_palette(self) -> None:
        def search(text):
            self.search.setText(text)
            self.master_search()
        self.command_palette = CommandPalette(self.palette_commands(), search, self)
        self.command_palette.show()
        self.command_palette.input.setFocus()

    def show_alert(self, alert_id: str) -> None:
        """Open the Alerts screen with `alert_id` selected."""
        alerts = self.views["alerts"]
        alerts.pending_select = alert_id
        if self.stack.currentWidget() is alerts:
            alerts.refresh()
        else:
            self.go_to("alerts")

    # ── shared actions ───────────────────────────────────────────────────────
    SCAN_COOLDOWN_S = 60
    SCAN_LIMIT = 15  # same as the HTML dashboard's "Scan now"

    def _scan_views(self):
        return [v for v in (self.views.get("home"), self.views.get("watchlist")) if hasattr(v, "set_scan_result")]

    def scan_now(self) -> None:
        """Manual scan of the first SCAN_LIMIT watchlist symbols and the forecast-added stocks, in a worker."""
        from app.services import scan_service
        from desktop.workers import with_session

        if self._scanning or self._scan_wait:          # also stops the command palette and the keyboard
            self.status.showMessage("A scan is running." if self._scanning else
                                    f"Next scan possible in {self._scan_wait} s.", 5_000)
            return
        self._scanning = True
        for v in self._scan_views():
            v.set_scan_running(True)

        def failed(message, tb):
            self._start_scan_cooldown()
            self.show_error(message, tb)

        run_async(
            with_session(lambda db: scan_service.run_watchlist_scan(db, scan_service.scan_list(db, self.SCAN_LIMIT), mode="manual")),
            on_result=self._scan_done, on_error=failed, owner=self,
        )

    def _start_scan_cooldown(self) -> None:
        """Repeated scans would use up the Fyers rate limit: the buttons count down before the next one."""
        self._scanning, self._scan_wait = False, self.SCAN_COOLDOWN_S
        self._scan_timer.start(1000)
        self._show_scan_wait()

    def _scan_tick(self) -> None:
        self._scan_wait = max(0, self._scan_wait - 1)
        if not self._scan_wait:
            self._scan_timer.stop()
        self._show_scan_wait()

    def _show_scan_wait(self) -> None:
        for v in self._scan_views():
            v.set_scan_running(False, self._scan_wait)

    def _scan_done(self, result: dict) -> None:
        self._start_scan_cooldown()
        for v in self._scan_views():
            v.set_scan_result(result)
        if result.get("status") == "already_running":
            self.status.showMessage(result.get("message") or "Scan already running", 10_000)
        current = self.stack.currentWidget()
        if hasattr(current, "refresh"):
            current.refresh()
        self.refresh_status()

    def open_fyers_login(self) -> None:
        from desktop.dialogs.fyers_login import FyersLoginDialog
        FyersLoginDialog(self).exec()

    def _toggle_scheduler(self, on: bool):
        self.set_scheduler(on)

    def set_scheduler(self, on: bool, after=None):
        """Start/stop the scheduler in a worker (status bar toggle and System screen)."""
        interval = self.settings.scan_interval_minutes
        fn = (lambda: self._start_fn(interval)) if on else self._stop_fn

        def done(_=None):
            self.refresh_status()
            if after:
                after()

        self.run_task(fn, done)

    # ── settings ─────────────────────────────────────────────────────────────
    def open_settings(self, reviewer: bool = False):
        from desktop.settings_dialog import SettingsDialog
        dlg = SettingsDialog(self.settings, self)
        if reviewer:
            dlg.reviewer.setFocus()
        if dlg.exec():
            before, self.settings = self.settings, dlg.result_settings()
            if before.start_with_windows != self.settings.start_with_windows:
                from desktop import autostart
                autostart.set_enabled(self.settings.start_with_windows)
            save_settings(self.settings, self._settings_path)
            import os
            os.environ["NIRIKSHAK_DATA_PROVIDER"] = self.settings.data_provider
            theme.reduce_motion = bool(getattr(self.settings, "reduce_motion", False))

    def closeEvent(self, event):
        from app.services import presentation_service
        presentation_service.active = False
        self._closing = True
        self._timer.stop()
        self._clock.stop()
        self._scan_timer.stop()
        self._data_timer.stop()
        QThreadPool.globalInstance().waitForDone(5000)  # let in-flight workers finish
        event.accept()

