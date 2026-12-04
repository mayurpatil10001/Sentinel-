"""
Instruments: securities master table + detail (baselines, open alerts, this
instrument's alerts). Dropped from the HTML dossier: "tick logs archived with
SHA-256 seals" (not true) and the money formatting of average order SIZE
(it is a quantity of shares).
"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSplitter, QVBoxLayout, QWidget

from app.services import alerts_service, instruments_service
from desktop.views.base import BaseView
from desktop.widgets.common import make_table
from desktop.widgets.components import EvidenceChart, InfoBanner, card

COLUMNS = [
    ("symbol", "Symbol", "text"),
    ("exchange", "Exchange", "text"),
    ("instrument_type", "Asset type", "text"),
    ("underlying_symbol", "Underlying", "text"),
    ("avg_daily_volume_30d", "Avg daily volume (30D, shares)", "int"),
    ("avg_order_size_30d", "Avg order size (shares)", "int"),
    ("avg_daily_turnover_30d", "Avg daily turnover", "money"),
    ("state", "Current state", "text"),
    ("open_alert_count", "Open alerts (24h)", "int"),
]
ALERT_COLUMNS = [
    ("pattern_type", "Pattern", "text"),
    ("severity", "Severity", "severity"),
    ("score", "Rule Score", "float3"),
    ("status", "Status", "text"),
    ("event_date", "Event date", "text"),
    ("source", "Source", "text"),
]


def instrument_detail(db, instrument_id: str, include_demo: bool) -> dict:
    inst = instruments_service.get_instrument(db, instrument_id)
    alerts = alerts_service.list_alerts(db, instrument_id=instrument_id, page_size=200,
                                        include_demo=include_demo)["items"]
    return {"instrument": inst.model_dump(), "alerts": alerts}


def _prices(symbol: str) -> list:
    """The last 60 stored trading days (oldest first); [] without a market store (chart shows its empty state)."""
    from datetime import date
    try:
        return instruments_service.price_window(symbol, date.today().isoformat(), before=60, after=0)
    except Exception:
        return []


class InstrumentsView(BaseView):
    key = "instruments"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.pending_select = None
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search symbol, exchange, asset type or underlying")
        self.search.textChanged.connect(self.apply_filter)
        refresh = QPushButton("↻ Refresh")
        refresh.clicked.connect(self.refresh)
        bar = QHBoxLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(refresh)

        self.table, self.model, self.proxy = make_table(COLUMNS, empty_text="No instruments match.")
        self.table.selectionModel().selectionChanged.connect(self._selected)
        master, ml = card("Securities master")
        ml.addLayout(bar)
        ml.addWidget(self.table, 1)

        # detail: header, facts, price chart, this instrument's alerts
        self.detail_title = QLabel("Select an instrument")
        self.detail_title.setObjectName("cardTitle")
        self.detail_body = QLabel("")
        self.detail_body.setObjectName("muted")
        self.detail_body.setWordWrap(True)
        self.detail_body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.chart = EvidenceChart()
        self.chart.setMinimumHeight(260)
        self.alerts, self.alerts_model, _ = make_table(ALERT_COLUMNS, empty_text="No alerts for this instrument.")
        self.alerts.doubleClicked.connect(self._open_alert)
        self.alerts.setMinimumHeight(150)
        body = QWidget()
        d = QVBoxLayout(body)
        d.setContentsMargins(0, 0, 6, 0)
        d.setSpacing(12)
        facts, fl = card()
        fl.addWidget(self.detail_title)
        fl.addWidget(self.detail_body)
        chart_card, cl = card("Price and volume", hint="last 60 stored trading days · unadjusted")
        cl.addWidget(self.chart)
        alerts_card, al = card("Alerts for this instrument", hint="double-click to open")
        al.addWidget(self.alerts, 1)
        for c in (facts, chart_card, alerts_card):
            d.addWidget(c)
        d.addStretch(1)
        detail = QScrollArea()
        detail.setWidget(body)
        detail.setWidgetResizable(True)
        detail.setFrameShape(QScrollArea.NoFrame)
        detail.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        split = QSplitter()
        split.addWidget(master)
        split.addWidget(detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(12)
        layout.addWidget(InfoBanner("30-day baselines as stored for each instrument. 'Current state' is the "
                                    "highest-severity open alert detected in the last 24 hours."))
        layout.addWidget(split, 1)
        self.tables = [("Instruments", self.table), ("Instrument alerts", self.alerts)]

    def refresh(self) -> None:
        self.load(instruments_service.list_instruments, on_result=self._loaded)

    def _loaded(self, items) -> None:
        rows = []
        for i in items:
            r = i.model_dump()
            r["state"] = r["last_alert_severity"] or "Clean"
            rows.append(r)
        self.model.set_rows(rows)
        self.apply_filter()
        if self.pending_select:
            for r in range(self.proxy.rowCount()):
                if self.proxy.source_row(r)["id"] == self.pending_select:
                    self.table.selectRow(r)
                    break
            self.pending_select = None

    def apply_filter(self) -> None:
        q = self.search.text().strip().lower()
        self.proxy.set_predicate(lambda r: not q or q in " ".join(
            str(r.get(k) or "") for k in ("symbol", "exchange", "instrument_type", "underlying_symbol")).lower())

    def _selected(self, *_) -> None:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            inst = self.proxy.source_row(rows[0].row())
            self.load(instrument_detail, inst["id"], self.demo, on_result=self._detail)
            sym = inst["symbol"]
            self.run(lambda: _prices(sym), lambda r: self._chart(sym, r))

    def _detail(self, d: dict) -> None:
        i = d["instrument"]
        self.detail_title.setText(f"{i['symbol']} ({i['exchange']})")
        fmt = lambda v, unit="": "—" if v is None else f"{v:,.0f}{unit}"
        self.detail_body.setText(
            f"Segment: {i['instrument_type']} · {i['exchange']}"
            + (f" · underlying {i['underlying_symbol']}" if i.get("underlying_symbol") else "") + "\n"
            f"Current state: {i['last_alert_severity'] or 'Clean (no open alert in the last 24 h)'}\n"
            f"Avg daily volume (30D): {fmt(i['avg_daily_volume_30d'], ' shares')}\n"
            f"Avg order size (30D): {fmt(i['avg_order_size_30d'], ' shares')}\n"
            f"Avg daily turnover (30D): " + ("—" if i["avg_daily_turnover_30d"] is None
                                             else f"₹{i['avg_daily_turnover_30d']:,.0f}")
        )
        self.alerts_model.set_rows(d["alerts"])

    def _chart(self, symbol: str, rows: list) -> None:
        cur = self.table.selectionModel().selectedRows()
        if cur and self.proxy.source_row(cur[0].row())["symbol"] == symbol:      # still the selected one
            self.chart.set_series(rows, None)

    def _open_alert(self, index) -> None:
        row = self.alerts_model.row(self.alerts.model().mapToSource(index).row())
        self.ctx.show_alert(row["id"])
