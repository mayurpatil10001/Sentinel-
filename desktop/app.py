"""QApplication setup: settings → environment → DB → theme → main window."""
import logging
import sys
from pathlib import Path

RESOURCES = Path(__file__).parent / "resources"


def offer_replay_adoption(window, settings, ask=None) -> dict | None:
    """
    Once, when there is a real-data replay and the app has no champion of its own: offer to copy the replay's last
    champion and KB state into the app's AI folder (the replay's files are only read). A replay that stopped before the
    stored data ends is offered too, labelled partial.
    """
    from desktop.settings import ai_dir, market_dir, save_settings
    from app.services import adopt_service
    if settings.replay_adoption_answered:
        return None
    try:
        st = adopt_service.status(market_dir(settings), ai_dir(settings))
    except Exception:
        return None
    if not st["offer"]:
        return None
    if ask is None:
        from PySide6.QtWidgets import QMessageBox
        ask = lambda text: QMessageBox.question(window, "Adopt the replay's model?", text) == QMessageBox.Yes
    state = "is PARTIAL: it stopped at" if st["partial"] else "finished: it reached"
    yes = ask(f"The real-data replay {state} {st['replay_last_day']}. Copy its last champion model and "
              "knowledge base into this app, so it doesn't start learning from zero? The replay's own files "
              "are not changed.")
    settings.replay_adoption_answered = True
    save_settings(settings)
    if not yes:
        return {"adopted": False}
    out = adopt_service.adopt(market_dir(settings), ai_dir(settings))
    return {"adopted": True, **out}


def offer_warm_start(window, settings, ask=None) -> bool:
    """Once, when the anomaly models can't score yet and backfilled days are stored: offer to learn from them now."""
    from desktop.settings import save_settings
    if settings.warm_start_answered:
        return False
    try:
        from app.platform.profile import get_platform
        from app.services.daily_service import warm_start_status
        st = warm_start_status(get_platform())
    except Exception:
        return False
    if not st["needed"]:
        return False
    if ask is None:
        from PySide6.QtWidgets import QMessageBox
        ask = lambda text: QMessageBox.question(window, "Warm start from backfill?", text) == QMessageBox.Yes
    yes = ask("The anomaly models have not learned enough to score anything yet. Learn now from the last "
              f"{min(st['days_available'], 250)} stored trading days? It runs in the background and writes no alerts.")
    settings.warm_start_answered = True
    save_settings(settings)
    if yes:
        window.views["briefing"].warm_start()
    return yes


def maybe_autostart(settings) -> bool:
    """Start the scheduler only in live mode and if the user turned on 'Auto-start scheduler' (off by default)."""
    if not settings.auto_start_scheduler or settings.mode != "live":
        return False
    from app.scheduler import start_scheduler
    start_scheduler(interval_minutes=settings.scan_interval_minutes)
    return True


def load_env_files(app_dir: Path) -> None:
    """
    Secrets come from .env only. Running from source, that's the repo's .env
    (loaded by the backend modules). A packaged .exe has no repo, so the app
    also reads %APPDATA%/Nirikshak/.env. Existing environment variables win.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    for env in (app_dir / ".env", Path(__file__).resolve().parents[1] / ".env"):
        if env.is_file():
            load_dotenv(env, override=False)


def setup_logging(log_dir: Path) -> Path:
    """Log to %APPDATA%/Nirikshak/logs/desktop.log (never next to the exe)."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "desktop.log"
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(log_file, encoding="utf-8")],
    )
    return log_file


def offer_legacy_import(settings, parent=None, ask=None, search_dirs=None) -> dict:
    """
    First launch only: if ./sentinel_dev.db exists and the desktop DB is empty,
    ask whether to import it (copy, never move). Returns the imported row
    counts, or {} if nothing was imported. `ask(question) -> bool` is
    injectable for tests; by default it is a Yes/No message box.
    """
    from desktop.legacy_import import find_legacy_db, import_legacy_db, should_offer
    from desktop.settings import save_settings

    if settings.legacy_import_offered:
        return {}
    legacy = find_legacy_db(search_dirs or [Path.cwd(), Path(__file__).resolve().parents[1]])
    if not should_offer(legacy, Path(settings.db_path)):
        return {}

    if ask is None:
        from PySide6.QtWidgets import QMessageBox

        def ask(question):
            return QMessageBox.question(parent, "Import existing data?", question) == QMessageBox.Yes

    settings.legacy_import_offered = True
    save_settings(settings)
    question = (
        f"Found an existing database from the API server:\n{legacy}\n\n"
        f"Copy it into the desktop database?\n{settings.db_path}\n\n"
        "The original file is not moved or changed."
    )
    if not ask(question):
        logging.getLogger(__name__).info("Legacy database import declined: %s", legacy)
        return {}
    return import_legacy_db(legacy, Path(settings.db_path))


def main(argv=None) -> int:
    from desktop.settings import APP_DIR, apply_to_environment, load_settings

    settings = load_settings()
    setup_logging(APP_DIR / "logs")
    load_env_files(APP_DIR)
    # Must happen before any app.* import: app.db.session reads DATABASE_URL at import.
    apply_to_environment(settings)
    Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)

    from PySide6.QtWidgets import QApplication

    qt_app = QApplication(argv if argv is not None else sys.argv)
    # Before the app's DB engine first connects, so the copy lands in an untouched file.
    offer_legacy_import(settings)

    from app.db.session import init_db
    from desktop.main_window import MainWindow

    init_db()  # also migrates an imported older schema
    from app.db.session import SessionLocal
    from app.services.verdict_service import bootstrap
    _db = SessionLocal()
    try:
        bootstrap(_db)          # closed-alert outcomes → analyst verdicts (once)
        try:                    # instruments without 30-day baselines get them from the backfilled CM data
            from app.platform.profile import get_platform
            from app.services import baseline_service
            baseline_service.refresh_if_missing(_db, get_platform())
        except Exception as e:
            _db.rollback()
            logging.getLogger(__name__).warning("Instrument baselines not filled: %s", e)
    finally:
        _db.close()
    qt_app.setApplicationName("Nirikshak")
    from PySide6.QtGui import QIcon
    icon = RESOURCES / "nirikshak.ico"
    if icon.exists():
        qt_app.setWindowIcon(QIcon(str(icon)))
    from desktop import theme
    theme.apply(qt_app)          # bundled fonts + stylesheet generated from the colour tokens + chart defaults

    window = MainWindow(settings)
    window.go_to("briefing")   # the Daily Briefing is the first screen
    window.show()
    if not offer_warm_start(window, settings):
        offer_replay_adoption(window, settings)
    maybe_autostart(settings)
    code = qt_app.exec()
    from PySide6.QtCore import QThreadPool
    QThreadPool.globalInstance().waitForDone(5000)

    from app.scheduler import stop_scheduler
    stop_scheduler()  # releases the scan lease if we held it
    return code
