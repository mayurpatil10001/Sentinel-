"""
tests/conftest.py
==================
Session-scoped fixtures shared across all test modules.
"""
import os
import subprocess
import pytest

# Desktop (Qt) tests run headless: no window server needed.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Tests never write a real database: any code path that opens the global SessionLocal without a fixture lands
# in a throw-away file, not the repo's ./sentinel_dev.db (2026-11-30: a test near-miss went there and the
# desktop's legacy import copied it into the live DB). Set before any app module is imported.
import tempfile as _tempfile  # noqa: E402

_TEST_DB_DIR = _tempfile.mkdtemp(prefix="nirikshak_pytest_")
os.environ["DATABASE_URL"] = f"sqlite:///{_TEST_DB_DIR}/pytest_{os.getpid()}.db".replace("\\", "/")
os.environ.pop("SENTINEL_MODE", None)            # tests are never live mode (the live guard tests set it)
# ... and never see (or call the broker with) the user's real Fyers token
os.environ["SENTINEL_TOKEN_PATH"] = f"{_TEST_DB_DIR}/no_fyers_token.json".replace("\\", "/")


def _git_porcelain_set() -> set[str]:
    """Return the set of 'code filename' lines from git status --porcelain."""
    result = subprocess.run(
        ["git", "status", "--porcelain"],
        capture_output=True, text=True, check=False,
    )
    return set(result.stdout.splitlines())


# Capture git working-tree state once at the START of the session, before any
# test runs. The cleanliness test compares against this snapshot so that
# intentional pre-commit edits (Phase 0 fixes, etc.) are not falsely flagged.
_GIT_STATUS_AT_SESSION_START: set[str] = set()


def pytest_sessionstart(session):
    """Called once at the very beginning of the test session."""
    global _GIT_STATUS_AT_SESSION_START
    # Refresh the git index stat-cache BEFORE snapshotting so that files whose
    # on-disk mtime changed (e.g. due to Python writing __pycache__ for this
    # very file) are not falsely reported as "modified" by later git-status calls.
    subprocess.run(
        ["git", "update-index", "--refresh", "-q"],
        capture_output=True, check=False,
    )
    _GIT_STATUS_AT_SESSION_START = _git_porcelain_set()


@pytest.fixture(scope="session")
def git_status_baseline() -> set[str]:
    """Provide the git-porcelain snapshot taken before any test ran."""
    return _GIT_STATUS_AT_SESSION_START



# ── Desktop (Qt) test fixtures ────────────────────────────────────────────────
# Imports are inside the fixtures, so this file needs neither Qt nor PySide6.
from sqlalchemy import create_engine as _create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker as _sessionmaker  # noqa: E402


def _finish_workers():
    """Background loads end, and deliver their results, while the test's DB and dialog stand-ins are still in place.
    Later they would fail on the real ones and open a real (modal) error dialog."""
    import sys
    if "PySide6.QtWidgets" in sys.modules:
        from PySide6.QtCore import QThreadPool
        from PySide6.QtWidgets import QApplication
        QThreadPool.globalInstance().waitForDone(10_000)
        if QApplication.instance() is not None:
            QApplication.processEvents()


@pytest.fixture
def memory_db(monkeypatch, tmp_path):
    """
    Throwaway DB set up like production: a SQLite file in WAL mode, one
    connection per session. (A shared in-memory StaticPool connection let one
    worker's session close roll back another worker's write mid-transaction.)
    """
    import app.db.session as session_mod
    import app.scheduler as sched
    from app.db.models import Base

    engine = _create_engine(f"sqlite:///{tmp_path / 'test.db'}", connect_args={"check_same_thread": False})
    session_mod.enable_sqlite_pragmas(engine)
    Base.metadata.create_all(engine)
    factory = _sessionmaker(bind=engine)
    monkeypatch.setattr(session_mod, "SessionLocal", factory)
    monkeypatch.setattr(sched, "SessionLocal", factory)
    yield factory
    _finish_workers()


@pytest.fixture
def error_dialogs(monkeypatch):
    """QMessageBox.critical records its message instead of opening a modal box."""
    import desktop.main_window as mw

    shown = []
    monkeypatch.setattr(mw.QMessageBox, "critical", lambda *a, **k: shown.append(a[2]))
    yield shown
    _finish_workers()


@pytest.fixture(autouse=True)
def _isolated_ai_data(monkeypatch, tmp_path):
    """Market store / ingest state / AI stores go to a per-test temp dir, never the repo's var/."""
    import app.platform.profile as profile

    monkeypatch.setenv("NIRIKSHAK_DATA_DIR", str(tmp_path / "nirikshak_data"))
    # "" = the data dir above. setenv, not delenv: pytest restores a delenv'd variable only if it existed, so
    # settings.apply_to_environment's setdefault once leaked the real %APPDATA% AI folder into later tests.
    monkeypatch.setenv("NIRIKSHAK_AI_DIR", "")
    monkeypatch.delenv("NIRIKSHAK_PROFILE", raising=False)
    monkeypatch.setattr(profile, "_shared", None)


@pytest.fixture(autouse=True)
def _no_real_upstox_token(monkeypatch):
    """The real Upstox token in .env never reaches a test: no Upstox provider, no network, unless a test sets a fake."""
    import dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)   # modules imported later can't re-read .env
    import data.ingest.fyers_auth  # noqa: F401  (these load .env when first imported: do it before the delenv)
    import data.ingest.market_data as md
    import data.ingest.upstox  # noqa: F401
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN", raising=False)
    monkeypatch.delenv("UPSTOX_ANALYTICS_TOKEN_EXPIRES", raising=False)
    monkeypatch.setenv("NIRIKSHAK_DATA_PROVIDER", "")   # "" = config order; setenv so the Settings choice is undone
    monkeypatch.setattr(md, "_router", None)
    monkeypatch.setattr(md, "_upstox", None)


@pytest.fixture(autouse=True)
def _no_context_downloads(monkeypatch):
    """The Review Queue's context checks never reach NSE from a test."""
    from app.services import context_service

    def refuse(url, json_api):
        raise ConnectionError("no network in tests")
    monkeypatch.setattr(context_service, "_request", refuse)
    monkeypatch.setattr(context_service, "_paused_until", 0.0)


@pytest.fixture(autouse=True)
def _drain_qt_workers():
    """After each test, let background Qt workers finish so none outlives its test."""
    yield
    import sys
    if "PySide6.QtCore" in sys.modules:
        import gc
        from PySide6.QtCore import QThreadPool
        QThreadPool.globalInstance().waitForDone(10_000)
        # Free the finished test's widgets here, on the GUI thread. Left to the
        # cyclic GC they could be collected later on a worker thread, and Qt
        # objects destroyed off their own thread crash the process.
        gc.collect()


def pytest_collection_modifyitems(config, items):
    """tests/stress/ is slow. Live (network) tests count as slow too: `-m "not slow"` replaces the
    ini's `-m "not live"`, and the between-phase run must never call NSE."""
    for item in items:
        if "stress" in item.path.parts or item.get_closest_marker("live") or item.get_closest_marker("nightly"):
            item.add_marker(pytest.mark.slow)


def pytest_xdist_auto_num_workers(config):
    """-n auto: each worker imports SciPy/statsmodels/Qt (~400 MB); 12 workers ran this laptop out of memory."""
    return min(3, os.cpu_count() or 1)
