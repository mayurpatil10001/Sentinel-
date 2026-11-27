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
        for key, title, description in VIEWS:
            self.nav.addItem(title)
            self.stack.addWidget(StubView(key, title, description))
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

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
        self.run_task(self._status_fn, self.status.update_status)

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

