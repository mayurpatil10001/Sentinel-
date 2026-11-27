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
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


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


class WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(str, str)      # (message, traceback)


class Worker(QRunnable):
    def __init__(self, fn: Callable[[], Any]):
        super().__init__()
        self.fn = fn
        self.signals = WorkerSignals()

    def run(self) -> None:
        try:
            out = ensure_detached(self.fn())
        except Exception as e:
            self._emit(self.signals.error, str(e) or type(e).__name__, traceback.format_exc())
        else:
            self._emit(self.signals.result, out)

    @staticmethod
    def _emit(signal, *args) -> None:
        try:
            signal.emit(*args)
        except RuntimeError:
            pass  # app shut down while this worker was running; nobody is listening


# Workers (and their signal objects) must outlive the caller's reference until
# they finish, or Python may collect them mid-run and the result is lost.
_ACTIVE: set = set()


def run_async(
    fn: Callable[[], Any],
    on_result: Optional[Callable[[Any], None]] = None,
    on_error: Optional[Callable[[str, str], None]] = None,
    pool: Optional[QThreadPool] = None,
) -> Worker:
    worker = Worker(fn)
    worker.setAutoDelete(False)
    _ACTIVE.add(worker)
    worker.signals.result.connect(lambda *_: _ACTIVE.discard(worker))
    worker.signals.error.connect(lambda *_: _ACTIVE.discard(worker))
    if on_result:
        worker.signals.result.connect(on_result)
    if on_error:
        worker.signals.error.connect(on_error)
    (pool or QThreadPool.globalInstance()).start(worker)
    return worker
