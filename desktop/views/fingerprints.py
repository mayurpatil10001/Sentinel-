"""Fingerprint Library (NIRIKSHAK_JKL_SPEC K4): past confirmed cases, and the cases one stock resembles."""
from __future__ import annotations

from datetime import date

import pyqtgraph as pg
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton

from app.nirikshak_ai.network import DISCLAIMER
from desktop import theme
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, make_table
from desktop.widgets.components import InfoBanner, card, titled_card
from desktop.workers import with_session

COLUMNS = [("label", "Case", "text"), ("symbol", "Stock", "text"), ("kind", "Kind", "text"), ("period", "Period", "text"),
           ("status_text", "Status", "text"), ("url", "Source order", "text")]
STATUS = {"confirmed": "ready to compare", "needs_prices": "prices not downloaded", "no_price_data": "no NSE price data"}


def _fp():
    from app.services import fingerprint_service
    return fingerprint_service


def _platform():
    from app.platform.profile import get_platform
    return get_platform()


def told(fn):
    """A worker job whose expected refusals (market hours, a site saying no, a missing field) come back as text."""
    def job(db):
        from app.ingest.fetch import SourceRefused
        try:
            return fn(db)
        except (ValueError, RuntimeError, SourceRefused) as e:
            return str(e)
    return with_session(job)


def lines(plot, series: list) -> None:
    """[(name, values)] as lines; the first one is the stock or the main measure."""
    plot.clear()
    for i, (name, values) in enumerate(series):
        plot.plot(list(range(1, len(values) + 1)), values, name=name, pen=pg.mkPen(theme.color(theme.series(i)), width=2.5 if i == 0 else 1.5))


def plot_widget(bottom: str, left: str, height: int):
    p = pg.PlotWidget()
    p.addLegend(offset=(8, 1), colCount=4)
    p.getViewBox().setDefaultPadding(0.12)             # room for the legend above the lines
    p.setLabel("bottom", bottom)
    p.setLabel("left", left)
    p.setFixedHeight(height)
    p.setMouseEnabled(False, False)
    return p


class ResemblesCard:
    """"Resembles" on the investigation page: hidden until the stock has a match."""

    def __init__(self, view):
        self.view = view
        self.frame, lay = card("Resembles", hint="past confirmed cases")
        self.plot = plot_widget("Days since the start", "Return vs peers (σ, summed)", 200)
        self.text = QLabel("")
        self.text.setWordWrap(True)
        for w in (self.plot, self.text, Banner(DISCLAIMER, "warn")):
            lay.addWidget(w)
        self.frame.hide()

    def load(self, symbol: str, day, current) -> None:
        self.frame.hide()
        if symbol and day:
            self.view.load(_fp().resembles, symbol, date.fromisoformat(str(day)[:10]), on_result=lambda r: current() and self.show(symbol, r))

    def show(self, symbol: str, r: dict) -> None:
        if r["matches"]:
            lines(self.plot, [(symbol, r["own"]), *((m["case_label"], m["path"]) for m in r["matches"])])
            self.text.setText(f"On {r['day']}:\n" + "\n".join(f"{m['similarity']:.0%}  {m['reason']}" for m in r["matches"]))
            self.frame.show()


class FingerprintView(BaseView):
    key = "fingerprints"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.table, self.model, self.proxy = make_table(COLUMNS, empty_text="No cases yet. Confirm SEBI orders in SEBI Import, or give confirmed verdicts.")
        self.table.selectionModel().selectionChanged.connect(lambda *_: self.show_case())
        self.tables = [("Fingerprint library", self.table)]
        self.plot = plot_widget("Step (the case's period in 40 steps)", "σ from its average", 260)
        self.prices, self.rebuild = QPushButton("Download prices"), QPushButton("Rebuild library")
        self.prices.setToolTip("Downloads NSE prices for the selected case: its period and 60 days either side. Not during market hours.")
        self.prices.clicked.connect(self.download)
        self.rebuild.clicked.connect(lambda: self._job(lambda db: f"{_fp().rebuild(_platform(), db)} cases are ready to compare."))
        self.message = QLabel("")
        self.message.setWordWrap(True)
        bar = QHBoxLayout()
        bar.addWidget(self.message, 1)
        bar.addWidget(self.prices)
        bar.addWidget(self.rebuild)
        lay = self.page()
        lay.addWidget(InfoBanner(f"Cases come from SEBI orders you confirmed and alerts you confirmed. {DISCLAIMER}"))
        lay.addLayout(bar)
        lay.addWidget(titled_card("Cases", self.table, height=260), 1)
        lay.addWidget(titled_card("Shape of the selected case", self.plot))
        self.show_case()

    def refresh(self) -> None:
        self.load(_fp().library, on_result=self._loaded)

    def _loaded(self, rows: list) -> None:
        self.model.set_rows([{**r, "status_text": STATUS[r["status"]]} for r in rows])
        self.show_case()

    def _selected(self):
        rows = self.table.selectionModel().selectedRows()
        return self.proxy.source_row(rows[0].row()) if rows else None

    def show_case(self) -> None:
        c = self._selected()
        self.prices.setEnabled(bool(c) and c["status"] == "needs_prices")
        lines(self.plot, c["dna"] if c else [])

    def download(self) -> None:
        ref = self._selected()["ref"]
        self._job(lambda db: _fp().fetch_prices(_platform(), db, ref)["message"], "Downloading prices. A long period can take half an hour; you can keep working.")

    def _job(self, fn, text: str = "Working…") -> None:
        self.message.setText(text)
        self.prices.setEnabled(False)
        self.rebuild.setEnabled(False)

        def done(message):
            self.message.setText(message)
            self.rebuild.setEnabled(True)
            self.refresh()
        self.run(told(fn), done)
