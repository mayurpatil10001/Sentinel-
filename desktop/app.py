"""QApplication setup: settings → environment → DB → theme → main window."""
import sys
from pathlib import Path

RESOURCES = Path(__file__).parent / "resources"


def maybe_autostart(settings) -> bool:
    """Start the scheduler only if the user turned on 'Auto-start scheduler' (off by default)."""
    if not settings.auto_start_scheduler:
        return False
    from app.scheduler import start_scheduler
    start_scheduler(interval_minutes=settings.scan_interval_minutes)
    return True


def main(argv=None) -> int:
    from desktop.settings import apply_to_environment, load_settings

    settings = load_settings()
    # Must happen before any app.* import: app.db.session reads DATABASE_URL at import.
    apply_to_environment(settings)
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)

    from PySide6.QtWidgets import QApplication

    from app.db.session import init_db
    from desktop.main_window import MainWindow

    init_db()

    qt_app = QApplication(argv if argv is not None else sys.argv)
    qt_app.setApplicationName("Nirikshak")
    qss = RESOURCES / "dark.qss"
    if qss.exists():
        qt_app.setStyleSheet(qss.read_text(encoding="utf-8"))

    window = MainWindow(settings)
    window.show()
    maybe_autostart(settings)
    code = qt_app.exec()
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone(5000)

    from app.scheduler import stop_scheduler
    stop_scheduler()  # releases the scan lease if we held it
    return code
