"""Main window: sidebar navigation + stacked views, menus, status bar."""
import logging
from typing import Any, Callable, Optional

from PySide6.QtCore import QThreadPool, QTimer
from PySide6.QtWidgets import (
    QHBoxLayout, QListWidget, QMainWindow, QMessageBox, QStackedWidget, QWidget,
)

from desktop.settings import Settings, save_settings
from desktop.views import VIEWS, StubView
from desktop.widgets.status_bar import AppStatusBar
from desktop.workers import run_async

logger = logging.getLogger(__name__)

STATUS_REFRESH_MS = 10_000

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


def _real_views() -> dict:
    from desktop.views.alerts import AlertsView
    from desktop.views.home import HomeView
    from desktop.views.watchlist import WatchlistView
    return {"home": HomeView, "alerts": AlertsView, "watchlist": WatchlistView}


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

        self.setWindowTitle("NIRIKSHAK — Market Anomaly Surveillance")
        self.resize(1280, 800)

        self.nav = QListWidget()
        self.nav.setObjectName("sidebar")
        self.nav.setFixedWidth(200)
        self.stack = QStackedWidget()
        real = _real_views()
        self.views = {}
        for key, title, description in VIEWS:
            self.nav.addItem(title)
            view = real[key](self) if key in real else StubView(key, title, description)
            self.views[key] = view
            self.stack.addWidget(view)
        self.nav.currentRowChanged.connect(self._switch_view)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.nav)
        layout.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.status = AppStatusBar(self)
        self.setStatusBar(self.status)
        self.status.set_mode(settings.mode)
        self.status.scheduler_button.toggled.connect(self._toggle_scheduler)
        self.status.fyers_button.clicked.connect(self.open_fyers_login)
        self.nav.setCurrentRow(0)

        self._build_menus()

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_status)
        self._timer.start(STATUS_REFRESH_MS)
        self.refresh_status()

    # ── menus ────────────────────────────────────────────────────────────────
    def _build_menus(self):
        file_menu = self.menuBar().addMenu("&File")
        self.export_action = file_menu.addAction("Export…")
        self.export_action.setEnabled(False)
        self.export_action.setStatusTip("Export is available on table screens (Phase 2).")
        file_menu.addAction("Settings…", self.open_settings)
        file_menu.addSeparator()
        file_menu.addAction("Quit", self.close)

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("About", lambda: QMessageBox.about(self, "About NIRIKSHAK", ABOUT_TEXT))
        help_menu.addAction("Limitations", lambda: QMessageBox.information(self, "Limitations", LIMITATIONS_TEXT))

    # ── background work ──────────────────────────────────────────────────────
    def run_task(self, fn: Callable[[], Any], on_result: Optional[Callable[[Any], None]] = None):
        """Run fn in a worker thread; errors show a dialog instead of crashing."""
        return run_async(fn, on_result=on_result, on_error=self.show_error)

    def show_error(self, message: str, details: str = "") -> None:
        if details:
            logger.error("Background task failed: %s\n%s", message, details)
        QMessageBox.critical(self, "Something went wrong", message)

    def refresh_status(self):
        self.run_task(self._status_fn, self._status_loaded)

    def _status_loaded(self, st: dict) -> None:
        self.status.update_status(st)
        home = self.views.get("home")
        if hasattr(home, "set_fyers"):
            home.set_fyers(st.get("fyers") or {})

    # ── navigation ───────────────────────────────────────────────────────────
    def _switch_view(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        view = self.stack.widget(index)
        if hasattr(view, "refresh"):
            view.refresh()

    def go_to(self, key: str) -> None:
        self.nav.setCurrentRow([k for k, _, _ in VIEWS].index(key))

    def show_alert(self, alert_id: str) -> None:
        """Open the Alerts screen with `alert_id` selected."""
        alerts = self.views["alerts"]
        alerts.pending_select = alert_id
        if self.stack.currentWidget() is alerts:
            alerts.refresh()
        else:
            self.go_to("alerts")

    # ── shared actions ───────────────────────────────────────────────────────
    SCAN_LIMIT = 15  # same as the HTML dashboard's "Scan now"

    def _scan_views(self):
        return [v for v in (self.views.get("home"), self.views.get("watchlist")) if hasattr(v, "set_scan_result")]

    def scan_now(self) -> None:
        """Manual scan of the first SCAN_LIMIT watchlist symbols, in a worker."""
        from app.services import scan_service
        from desktop.workers import with_session

        for v in self._scan_views():
            v.set_scan_running(True)

        def failed(message, tb):
            for v in self._scan_views():
                v.set_scan_running(False)
            self.show_error(message, tb)

        run_async(
            with_session(scan_service.run_watchlist_scan,
                         scan_service.SCAN_WATCHLIST[: self.SCAN_LIMIT], mode="manual"),
            on_result=self._scan_done, on_error=failed,
        )

    def _scan_done(self, result: dict) -> None:
        for v in self._scan_views():
            v.set_scan_running(False)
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
        interval = self.settings.scan_interval_minutes
        fn = (lambda: self._start_fn(interval)) if on else self._stop_fn
        self.run_task(fn, lambda _=None: self.refresh_status())

    # ── settings ─────────────────────────────────────────────────────────────
    def open_settings(self):
        from desktop.settings_dialog import SettingsDialog
        dlg = SettingsDialog(self.settings, self)
        if dlg.exec():
            self.settings = dlg.result_settings()
            save_settings(self.settings, self._settings_path)

    def closeEvent(self, event):
        self._timer.stop()
        QThreadPool.globalInstance().waitForDone(5000)  # let in-flight workers finish
        event.accept()

