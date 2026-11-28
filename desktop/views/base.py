"""Base class for real (non-stub) views."""
from typing import Any, Callable, Optional

from PySide6.QtWidgets import QWidget

from desktop.workers import with_session


class BaseView(QWidget):
    """
    `ctx` is the MainWindow: it runs background tasks (errors → dialog) and
    knows the mode. Views never touch the DB on the UI thread.
    """
    key = ""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName(f"view_{self.key}")
        # (label, QTableView) pairs that File → Export can save as CSV
        self.tables: list = []

    @property
    def demo(self) -> bool:
        return self.ctx.settings.mode == "demo"

    def run(self, fn: Callable[[], Any], on_result: Optional[Callable[[Any], None]] = None):
        """Run a plain callable in a worker."""
        return self.ctx.run_task(fn, on_result)

    def load(self, service_fn: Callable, *args, on_result=None, **kwargs):
        """Run service_fn(db, *args, **kwargs) in a worker with its own session."""
        return self.ctx.run_task(with_session(service_fn, *args, **kwargs), on_result)

    def refresh(self) -> None:  # overridden
        pass
