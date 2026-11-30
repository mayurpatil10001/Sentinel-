"""Reusable widgets: stat tile, disclaimer banner, the themed DataTable, scan-activity chart."""
from typing import Optional

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHeaderView, QLabel, QStyle, QStyledItemDelegate, QTableView, QVBoxLayout,
)

from desktop import theme
from desktop.models.table_model import DictTableModel, FilterProxy

ROW_HEIGHT = 36
SCORE_KEYS = {"score", "anomaly_score", "case_priority"}       # 0–1 values drawn with a thin teal bar


class StatTile(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("statTile")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        self.title = QLabel(title.upper())
        self.title.setObjectName("tileTitle")
        self.value = QLabel("—")
        self.value.setObjectName("tileValue")
        self.sub = QLabel("")
        self.sub.setObjectName("tileSub")
        self.sub.setWordWrap(True)
        for w in (self.title, self.value, self.sub):
            layout.addWidget(w)

    def set(self, value, sub: str = "", token: Optional[str] = None) -> None:
        """token: a theme colour token for the value (e.g. "sev.critical"), or None."""
        self.value.setText(str(value))
        self.value.setStyleSheet(f"color: {theme.css(token)};" if token else "")
        self.sub.setText(sub)

    def on_click(self, fn, tip: str = "") -> "StatTile":
        """Make the tile open a screen (click anywhere on it)."""
        self._click = fn
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        self.setProperty("clickable", True)
        return self

    def mousePressEvent(self, event) -> None:
        if getattr(self, "_click", None) and event.button() == Qt.LeftButton:
            self._click()
        super().mousePressEvent(event)


class Banner(QLabel):
    """Visible disclaimer / warning strip (kind: info | warn | sample). The text is never changed by styling."""

    def __init__(self, text: str, kind: str = "info", parent=None):
        super().__init__(("ⓘ  " if kind == "info" else "") + text, parent)
        self.setWordWrap(True)
        self.setObjectName("banner")
        self.setProperty("kind", kind)


class CellDelegate(QStyledItemDelegate):
    """DataTable cells: severity as a pill, 0–1 scores with a thin teal bar behind the number, a 2 px teal edge
    on the selected row, hover in bg.raised."""

    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.columns = columns

    def paint(self, painter: QPainter, option, index) -> None:
        key, _h, kind = self.columns[index.column()]
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        painter.save()
        r = option.rect
        if selected:
            painter.fillRect(r, theme.color("bg.selected"))
            if index.column() == 0:
                painter.fillRect(r.x(), r.y(), 2, r.height(), theme.color("accent.teal"))
        elif hover:
            painter.fillRect(r, theme.color("bg.raised"))
        elif index.row() % 2:
            painter.fillRect(r, theme.color("bg.card"))
        else:
            painter.fillRect(r, theme.color("bg.card"))
            painter.fillRect(r, theme.color("bg.raised", 25))
        text = str(index.data(Qt.DisplayRole) or "")
        raw = index.data(Qt.UserRole + 2)
        mark = index.data(Qt.UserRole + 3)
        if kind == "severity" and text not in ("", "—"):
            tok = theme.severity_token(text)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setFont(theme.ui(11, 600))
            w = painter.fontMetrics().horizontalAdvance(text) + 18
            pill = QRectF(r.x() + 6, r.center().y() - 10, w, 20)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color(tok, 16))
            painter.drawRoundedRect(pill, 10, 10)
            painter.setPen(theme.color(tok))
            painter.drawText(pill, Qt.AlignCenter, text)
            painter.restore()
            return
        if key in SCORE_KEYS and isinstance(raw, (int, float)):
            frac = max(0.0, min(1.0, float(raw)))
            bar = QRectF(r.x() + 6, r.bottom() - 7, (r.width() - 12) * frac, 3)
            painter.setPen(Qt.NoPen)
            painter.setBrush(theme.color("accent.teal", 55))
            painter.drawRoundedRect(bar, 1.5, 1.5)
        opt = option
        opt.state &= ~QStyle.State_Selected        # background already painted
        opt.state &= ~QStyle.State_MouseOver
        opt.textElideMode = Qt.ElideRight
        if mark:                                   # synthetic row: small dashed "S" after the text
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setFont(option.font)
            opt.rect = r.adjusted(0, 0, -28, 0)        # the text elides before the marker
            tw = min(painter.fontMetrics().horizontalAdvance(text) + 8, opt.rect.width())
            box = QRectF(r.x() + tw + 6, r.center().y() - 8, 16, 16)
            dash = QPen(theme.color("ai.gold"))
            dash.setStyle(Qt.DashLine)
            painter.setPen(dash)
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(box, 4, 4)
            painter.setFont(theme.ui(9.5, 700))
            painter.drawText(box, Qt.AlignCenter, "S")
        painter.restore()
        super().paint(painter, opt, index)


class DataTable(QTableView):
    """QTableView with the theme, 36 px rows and a built-in empty state."""

    def __init__(self, empty_text: str = "Nothing to show yet.", parent=None):
        super().__init__(parent)
        self.empty_text = empty_text
        self.setMouseTracking(True)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self.model() is not None and self.model().rowCount() == 0:
            p = QPainter(self.viewport())
            p.setPen(theme.color("text.muted"))
            p.setFont(theme.ui(13))
            p.drawText(self.viewport().rect().adjusted(16, 16, -16, -16), Qt.AlignCenter | Qt.TextWordWrap,
                       self.empty_text)
            p.end()


def make_table(columns, decorate=None, parent=None, empty_text: str = "Nothing to show yet."):
    """A sortable, single-selection DataTable with its model and filter proxy."""
    model = DictTableModel(columns, decorate=decorate)
    proxy = FilterProxy()
    proxy.setSourceModel(model)
    view = DataTable(empty_text, parent)
    view.setModel(proxy)
    view.setItemDelegate(CellDelegate(columns, view))
    view.setSortingEnabled(True)
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.SingleSelection)
    view.setEditTriggers(QAbstractItemView.NoEditTriggers)
    view.verticalHeader().setVisible(False)
    view.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    view.horizontalHeader().setStretchLastSection(True)
    view.horizontalHeader().setMinimumSectionSize(56)
    view.horizontalHeader().setResizeContentsPrecision(40)   # size columns from 40 rows, not every row
    view.setTextElideMode(Qt.ElideRight)
    view.horizontalHeader().setHighlightSections(False)
    view.setShowGrid(False)
    view.setWordWrap(False)

    head = view.horizontalHeader()
    stretch = next((c for c, (k, _h, _t) in enumerate(columns) if k in ("pattern_type", "pattern")), None)

    def fit_columns():
        view.resizeColumnsToContents()
        fm = head.fontMetrics()
        for c, (_k, h, kind) in enumerate(columns):   # long text (explanations) stays readable
            w = max(min(view.columnWidth(c) + 16, 420), fm.horizontalAdvance(h) + 28)   # header never cut
            if decorate is not None and c == 0:
                w += 30                            # room for the dashed "S" marker
            view.setColumnWidth(c, max(w, 104) if kind == "severity" else w)   # room for "CRITICAL" pill
        if stretch is not None:                    # Pattern takes the spare width, elides when short of it
            head.setStretchLastSection(False)
            head.setSectionResizeMode(stretch, QHeaderView.Stretch)

    model.modelReset.connect(fit_columns)
    return view, model, proxy


class ScanRunChart(QFrame):
    """Scan activity: detections vs new alerts for the last scans, as grouped bars (pyqtgraph)."""

    def __init__(self, parent=None, last_n: int = 20):
        super().__init__(parent)
        import pyqtgraph as pg

        self.last_n = last_n
        self.setObjectName("chartFrame")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        sq = "<span style='color:{c}'>■</span>&nbsp;{t}"
        self.legend = QLabel("&nbsp;&nbsp;&nbsp;".join(sq.format(c=theme.css(tok), t=t) for tok, t in
                                                       ((theme.series(0), "detections"), (theme.series(1), "new alerts"))))
        self.legend.setObjectName("muted")

        layout.addWidget(self.legend)
        self.plot = pg.PlotWidget()
        self.plot.setMinimumHeight(180)
        theme.style_plot(self.plot)
        self.plot.setMenuEnabled(False)
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.hideButtons()
        self.empty = QLabel("No scans yet — run “Scan now” or start the scheduler.")
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.plot)
        layout.addWidget(self.empty)
        self.points = {"detections": [], "alerts_created": []}
        self.set_runs([])

    def set_runs(self, runs: list) -> None:
        import pyqtgraph as pg

        runs = [r for r in reversed(runs) if r.get("status") != "skipped"][-self.last_n:]  # oldest first
        self.points = {
            "detections": [r.get("detections") or 0 for r in runs],
            "alerts_created": [r.get("alerts_created") or 0 for r in runs],
        }
        self.plot.clear()
        self.empty.setVisible(not runs)
        self.plot.setVisible(bool(runs))
        self.legend.setVisible(bool(runs))
        if not runs:
            return
        x = list(range(1, len(runs) + 1))
        self.plot.addItem(pg.BarGraphItem(x=[i - 0.18 for i in x], height=self.points["detections"], width=0.34,
                                          brush=theme.color(theme.series(0)), pen=None, name="detections"))
        self.plot.addItem(pg.BarGraphItem(x=[i + 0.18 for i in x], height=self.points["alerts_created"],
                                          width=0.34, brush=theme.color(theme.series(1)), pen=None, name="new alerts"))
        step = max(1, len(x) // 10)              # whole scan numbers only
        self.plot.getAxis("bottom").setTicks([[(i, str(i)) for i in x[::step]]])
        top = max(self.points["detections"] + self.points["alerts_created"] + [1])
        ystep = max(1, -(-top // 4))
        self.plot.getAxis("left").setTicks([[(v, str(v)) for v in range(0, top + ystep, ystep)]])
        self.plot.setYRange(0, top * 1.15, padding=0)
        self.plot.setXRange(0.4, len(x) + 0.6, padding=0)


def pen(token: str, width: float = 2, alpha: float = 100) -> QPen:
    p = QPen(theme.color(token, alpha))
    p.setWidthF(width)
    p.setCosmetic(True)
    return p
