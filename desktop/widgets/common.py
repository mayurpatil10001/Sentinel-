"""Reusable widgets: stat tile, disclaimer banner, sortable table, scan-run chart."""
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHeaderView, QLabel, QTableView, QVBoxLayout,
)

from desktop.models.table_model import DictTableModel, FilterProxy


class StatTile(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("statTile")
        layout = QVBoxLayout(self)
        self.title = QLabel(title)
        self.title.setObjectName("tileTitle")
        self.value = QLabel("—")
        self.value.setObjectName("tileValue")
        self.sub = QLabel("")
        self.sub.setObjectName("tileSub")
        self.sub.setWordWrap(True)
        for w in (self.title, self.value, self.sub):
            layout.addWidget(w)

    def set(self, value, sub: str = "", color: Optional[str] = None) -> None:
        self.value.setText(str(value))
        self.value.setStyleSheet(f"color: {color};" if color else "")
        self.sub.setText(sub)

    def on_click(self, fn, tip: str = "") -> "StatTile":
        """Make the tile open a screen (click anywhere on it)."""
        self._click = fn
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setProperty("clickable", True)
        return self

    def set_accent(self, accent: Optional[str]) -> None:
        """Left accent strip showing the tile's state: red | amber | green | blue | None (neutral)."""
        self.setProperty("accent", accent or "none")
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event) -> None:
        if getattr(self, "_click", None) and event.button() == Qt.LeftButton:
            self._click()
        super().mousePressEvent(event)


class Banner(QLabel):
    """Visible disclaimer / warning strip (kind: info | warn | sample)."""

    def __init__(self, text: str, kind: str = "info", parent=None):
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setObjectName("banner")
        self.setProperty("kind", kind)


def make_table(columns, decorate=None, parent=None):
    """A sortable, single-selection QTableView with its model and filter proxy."""
    model = DictTableModel(columns, decorate=decorate)
    proxy = FilterProxy()
    proxy.setSourceModel(model)
    view = QTableView(parent)
    view.setModel(proxy)
    view.setSortingEnabled(True)
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.SingleSelection)
    view.setEditTriggers(QAbstractItemView.NoEditTriggers)
    view.verticalHeader().setVisible(False)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    view.horizontalHeader().setStretchLastSection(True)
    view.setAlternatingRowColors(True)
    view.setWordWrap(False)

    def fit_columns():
        view.resizeColumnsToContents()
        for c in range(model.columnCount()):  # long text (explanations) stays readable
            view.setColumnWidth(c, min(view.columnWidth(c), 420))

    model.modelReset.connect(fit_columns)
    return view, model, proxy


class ScanRunChart(QFrame):
    """Scan-run history: detections and new alerts per run (pyqtgraph)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        import pyqtgraph as pg

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.plot = pg.PlotWidget(background="#171b21")
        self.plot.showGrid(x=False, y=True, alpha=0.15)
        self.plot.setLabel("left", "count")
        self.plot.setLabel("bottom", "scan run (oldest → newest)")
        self.plot.addLegend(offset=(10, 10), labelTextColor="#c9d1d9")
        self.plot.setMenuEnabled(False)
        self.plot.setMouseEnabled(x=False, y=False)
        for ax in ("left", "bottom"):
            self.plot.getAxis(ax).setTextPen("#8a94a3")
            self.plot.getAxis(ax).setPen("#2f3843")
        self.empty = QLabel("No scan runs recorded yet.")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.plot)
        layout.addWidget(self.empty)
        self.points = {"detections": [], "alerts_created": []}
        self.set_runs([])

    def set_runs(self, runs: list) -> None:
        import pyqtgraph as pg

        runs = [r for r in reversed(runs) if r.get("status") != "skipped"]  # oldest first
        self.points = {
            "detections": [r.get("detections") or 0 for r in runs],
            "alerts_created": [r.get("alerts_created") or 0 for r in runs],
        }
        self.plot.clear()
        self.empty.setVisible(not runs)
        self.plot.setVisible(bool(runs))
        if runs:
            x = list(range(1, len(runs) + 1))
            self.plot.plot(x, self.points["detections"], pen=pg.mkPen("#4f9cf9", width=2), fillLevel=0,
                           brush=pg.mkBrush(79, 156, 249, 40), symbol="o", symbolSize=6,
                           symbolBrush="#4f9cf9", symbolPen=None, name="detections")
            self.plot.plot(x, self.points["alerts_created"], pen=pg.mkPen("#e3b341", width=2),
                           symbol="o", symbolSize=6, symbolBrush="#e3b341", symbolPen=None, name="new alerts")
            step = max(1, len(x) // 10)              # whole scan numbers only
            self.plot.getAxis("bottom").setTicks([[(i, str(i)) for i in x[::step]]])
            top = max(self.points["detections"] + self.points["alerts_created"] + [1])
            ystep = max(1, -(-top // 5))
            self.plot.getAxis("left").setTicks([[(v, str(v)) for v in range(0, top + ystep, ystep)]])
            self.plot.setYRange(0, top * 1.1, padding=0)
