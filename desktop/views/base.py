"""Base class for real (non-stub) views."""
from typing import Any, Callable, Optional

from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from desktop.workers import _guarded, with_session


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
        return self.ctx.run_task(fn, _guarded(self, on_result))

    def load(self, service_fn: Callable, *args, on_result=None, **kwargs):
        """Run service_fn(db, *args, **kwargs) in a worker with its own session."""
        return self.ctx.run_task(with_session(service_fn, *args, **kwargs), _guarded(self, on_result))

    def page(self) -> QVBoxLayout:
        """The screen's body layout inside a scroll area, so short windows scroll instead of squashing."""
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(24, 16, 24, 16)
        lay.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        return lay

    def refresh(self) -> None:  # overridden
        pass
