"""
Background work for the desktop app. The UI thread never touches the DB or
the network: every call runs in a QThreadPool worker and reports back
through Qt signals.

Rule: nothing that crosses back to the UI thread may be a database (ORM)
object. Workers open their own session, call a service (which returns
Pydantic schemas or dicts), close the session, and `ensure_detached()`
rejects any ORM row that slipped through — so the UI can never read a
lazily-loaded attribute on a session that is already closed.
"""
import traceback
from typing import Any, Callable, Optional

from pydantic import BaseModel
import shiboken6
from PySide6.QtCore import QCoreApplication, QObject, QThreadPool, Signal


def ensure_detached(obj: Any, _depth: int = 0) -> Any:
    """Raise TypeError if `obj` contains an SQLAlchemy ORM instance."""
    if _depth > 20:
        return obj
    if hasattr(obj, "_sa_instance_state"):
        raise TypeError(
            f"Worker returned a database object ({type(obj).__name__}); "
            "convert it to a schema or dict before it leaves the worker thread."
        )
    if isinstance(obj, BaseModel):
        for v in obj.__dict__.values():
            ensure_detached(v, _depth + 1)
    elif isinstance(obj, dict):
        for v in obj.values():
            ensure_detached(v, _depth + 1)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            ensure_detached(v, _depth + 1)
    return obj


def with_session(fn: Callable, *args, **kwargs) -> Callable[[], Any]:
    """A job that opens a session in the worker thread, calls fn(db, ...), closes it."""
    def job():
        from app.db.session import SessionLocal
        db = SessionLocal()
        try:
            return fn(db, *args, **kwargs)
        finally:
            db.close()
    return job


def presented(result: Any) -> Any:
    """In Presentation mode every result reaches the screens with names replaced by tokens."""
    from app.services import presentation_service
    return with_session(presentation_service.masker)()(result) if presentation_service.active else result


class WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(str, str)      # (message, traceback)


def _guarded(owner, callback):
    """Call `callback` only while `owner` (a QObject) still exists on the C++ side."""
    if owner is None or callback is None:
        return callback

    def call(*args):
        if shiboken6.isValid(owner):
            callback(*args)
    return call


def _emit(signal, *args) -> None:
    try:
        signal.emit(*args)
    except RuntimeError:
        pass  # app shut down while the job was running; nobody is listening


def run_async(
    fn: Callable[[], Any],
    on_result: Optional[Callable[[Any], None]] = None,
    on_error: Optional[Callable[[str, str], None]] = None,
    pool: Optional[QThreadPool] = None,
    owner=None,
) -> WorkerSignals:
    """
    Run fn in the thread pool; deliver its result (or error) on the GUI thread.

    Lifetime rules (Qt objects must only be destroyed on the thread that owns them):
      - the signals object is parented to the QApplication, so Python never
        deletes it (not even if a garbage-collection pass runs on a worker
        thread); it is removed with deleteLater() on the GUI thread once it
        has reported;
      - no QRunnable subclass: the pool runs a plain callable, so no Qt object
        lives in a reference cycle with the job.
    If `owner` is given, results/errors are dropped once it has been destroyed
    (e.g. a window closed while its data loaded).
    """
    signals = WorkerSignals(QCoreApplication.instance())
    if on_result:
        signals.result.connect(_guarded(owner, on_result))
    if on_error:
        signals.error.connect(_guarded(owner, on_error))
    signals.result.connect(signals.deleteLater)
    signals.error.connect(signals.deleteLater)

    def job() -> None:
        try:
            out = presented(ensure_detached(fn()))
        except Exception as e:
            _emit(signals.error, presented(str(e) or type(e).__name__), traceback.format_exc())
        else:
            _emit(signals.result, out)

    (pool or QThreadPool.globalInstance()).start(job)
    return signals
