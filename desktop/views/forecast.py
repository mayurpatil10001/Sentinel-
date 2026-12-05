"""Risk Forecast (NIRIKSHAK_JKL_SPEC L5): which stocks look most exposed, why, and how finished forecasts turned out."""
from __future__ import annotations

from collections import defaultdict

import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QGraphicsRectItem, QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView, QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget

from app.nirikshak_ai.forecast import DISCLAIMER
from desktop import theme
from desktop.views.base import BaseView
from desktop.views.fingerprints import told
from desktop.widgets.common import Banner, make_table, pen
from desktop.widgets.components import titled_card

SIZES = ("Small", "Medium", "Large")
COLUMNS = [("symbol", "Stock", "text"), ("risk_30d", "Risk", "float3"), ("risk_90d", "90-day risk", "float3"), ("weak_30d", "Surveillance-list risk", "float3"),
           ("drivers", "Main reasons", "text"), ("sector", "Industry", "text"), ("size", "Size by turnover", "text")]
LABEL_W, CELL_W, CELL_H = 250, 170, 26


def _overview(db):
    from app.services import forecast_service
    return forecast_service.overview(db)


class _Cell(QGraphicsRectItem):
    def __init__(self, view, key: tuple, rows: list, strength: float, x: float, y: float):
        super().__init__(x, y, CELL_W - 2, CELL_H - 2)
        self.view, self.key = view, key
        self.setBrush(theme.color("sev.critical", 8 + 52 * strength))
        self.setPen(pen("text.primary", 2) if view.picked == key else Qt.NoPen)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("\n".join([f"{key[0]}, {key[1].lower()}: {len(rows)} stocks"] + [f"{r['symbol']} {r['risk_30d']:.3f}: {r['drivers']}" for r in rows[:5]]))
        text = QGraphicsSimpleTextItem(f"{sum(r['risk_30d'] for r in rows) / len(rows):.3f}  ({len(rows)})", self)
        text.setBrush(theme.color("text.primary"))
        text.setPos(x + 8, y + 4)

    def mousePressEvent(self, event):
        self.view.pick(self.key)


class ForecastView(BaseView):
    key = "forecast"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.rows, self.picked = [], None
        self.status, self.record = QLabel(""), QLabel("")
        self.status.setObjectName("viewSubtitle")
        for w in (self.status, self.record):
            w.setWordWrap(True)
        self.scene = QGraphicsScene(self)
        self.heat = QGraphicsView(self.scene)
        self.heat.setRenderHint(QPainter.Antialiasing)
        self.heat.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.heat.setAccessibleName("Average 30-day risk by industry and size; the table below has the same data")
        self.everything = QPushButton("Show all stocks")
        self.everything.clicked.connect(lambda: self.pick(None))
        self.table, self.model, self.proxy = make_table(COLUMNS, empty_text="No forecast yet. The daily cycle makes one after each trading day.")
        self.add = QPushButton("Add to scan watchlist…")
        self.add.setEnabled(False)
        self.add.clicked.connect(self.add_stock)
        self.generate = QPushButton("Generate forecast for latest stored day")
        self.generate.setToolTip("Builds the forecast from the newest stored end-of-day data, without the rest of the daily cycle.")
        self.generate.clicked.connect(self.make_forecast)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.add.setEnabled(self._selected() is not None))
        bar = QWidget()
        bar.setObjectName("clear")
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.everything)
        row.addWidget(self.add)
        row.addWidget(self.generate)
        row.addWidget(self.message, 1)
        self.table.sortByColumn(1, Qt.DescendingOrder)
        self.tables = [("Risk forecast", self.table)]
        self.plot = pg.PlotWidget()
        self.plot.setLabel("bottom", "Forecast probability")
        self.plot.setLabel("left", "Share that came true")
        self.plot.setFixedHeight(220)
        self.plot.setMouseEnabled(False, False)
        lay = self.page()
        lay.addWidget(Banner(DISCLAIMER, "warn"))
        lay.addWidget(self.status)
        lay.addWidget(titled_card("Average risk by industry and size", self.heat, hint="hover for the reasons, click to list the stocks", height=420))
        lay.addWidget(titled_card("Stocks", bar, self.table, height=320), 1)
        lay.addWidget(titled_card("How finished forecasts turned out", self.record, self.plot))

    def refresh(self) -> None:
        self.load(_overview, on_result=self._loaded)

    def _loaded(self, r: dict) -> None:
        self.generate.setEnabled(True)
        self.rows = r["rows"]
        self.status.setText(r["label"] + (f". Forecast of {r['day']}." if r["day"] else "."))
        for column in (2, 3):                                                         # the rule index has no horizon
            self.table.setColumnHidden(column, not r.get("trained"))
        lines = []
        for h, t in r["record"].items():
            text = f"{h} days: {t['days']} finished forecast days checked, {t['positives']} confirmed cases in them"
            if t["precision_at_50"] is not None:
                text += f", {t['precision_at_50']:.1%} of each day's top 50 were confirmed"
            lines.append(text + (f", Brier score {t['brier']:.4f}, calibration error {t['ece']:.4f}." if t["curve"] else "."))
        self.record.setText("\n".join(lines))
        self.plot.clear()
        self.plot.setVisible(any(t["curve"] for t in r["record"].values()))
        for i, t in enumerate(r["record"].values()):
            if t["curve"]:
                c = theme.color(theme.series(i))
                self.plot.plot([b["mean_p"] for b in t["curve"]], [b["frac_pos"] for b in t["curve"]], pen=pg.mkPen(c, width=2), symbol="o", symbolBrush=c, symbolPen=None)
        self.pick(None)

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.proxy.source_row(rows[0].row())["symbol"] if rows else None

    def confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text) == QMessageBox.Yes

    def add_stock(self) -> None:
        from app.services import scan_service
        symbol = self._selected()
        who = (self.ctx.settings.reviewer_name or "").strip() or "desktop analyst"
        if symbol and self.confirm("Add to scan watchlist", f"Every live scan will also read {symbol} until you remove it in Watchlist. "
                                   f"At most {scan_service.MAX_FORECAST_STOCKS} forecast stocks can be added. Add {symbol}?"):
            self.run(told(lambda db: scan_service.add_forecast_stock(db, symbol, who)), self.message.setText)

    def make_forecast(self) -> None:
        from app.services import forecast_service
        self.generate.setEnabled(False)
        self.message.setText("Generating the forecast…")

        def done(text: str) -> None:
            self.generate.setEnabled(True)
            self.message.setText(text)
            self.refresh()
        self.run(told(forecast_service.generate_latest), done)

    def pick(self, key) -> None:
        self.picked = key
        self.add.setEnabled(False)
        self.model.set_rows([r for r in self.rows if key in (None, (r["sector"], r["size"]))])
        self.everything.setEnabled(key is not None)
        cells = defaultdict(list)
        for r in self.rows:
            cells[r["sector"], r["size"]].append(r)
        mean = {k: sum(r["risk_30d"] for r in v) / len(v) for k, v in cells.items()}
        low, span = min(mean.values(), default=0.0), (max(mean.values(), default=0.0) - min(mean.values(), default=0.0)) or 1.0
        self.scene.clear()
        for j, size in enumerate(SIZES):
            self._text(size, LABEL_W + j * CELL_W + 8, 0)
        for i, sector in enumerate(sorted({s for s, _ in cells}), 1):
            self._text(sector, 0, i * CELL_H + 4)
            for j, size in enumerate(SIZES):
                if (sector, size) in cells:
                    self.scene.addItem(_Cell(self, (sector, size), cells[sector, size], (mean[sector, size] - low) / span, LABEL_W + j * CELL_W, i * CELL_H))
        self.scene.setSceneRect(self.scene.itemsBoundingRect())

    def _text(self, text: str, x: float, y: float) -> None:
        item = self.scene.addSimpleText(text)
        item.setBrush(theme.color("text.secondary"))
        item.setPos(x, y)
