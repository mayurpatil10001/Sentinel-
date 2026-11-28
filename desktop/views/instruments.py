"""
Instruments: securities master table + detail (baselines, open alerts, this
instrument's alerts). Dropped from the HTML dossier: "tick logs archived with
SHA-256 seals" (not true) and the money formatting of average order SIZE
(it is a quantity of shares).
"""
from PySide6.QtWidgets import QLabel, QLineEdit, QPushButton, QSplitter, QVBoxLayout, QWidget, QHBoxLayout

from app.services import alerts_service, instruments_service
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, make_table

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


class InstrumentsView(BaseView):
    key = "instruments"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self.pending_select = None
        title = QLabel("Instruments")
        title.setObjectName("viewTitle")
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search symbol, exchange, asset type or underlying")
        self.search.textChanged.connect(self.apply_filter)
        refresh = QPushButton("↻ Refresh")
        refresh.clicked.connect(self.refresh)
        bar = QHBoxLayout()
        bar.addWidget(self.search, 1)
        bar.addWidget(refresh)

        self.table, self.model, self.proxy = make_table(COLUMNS)
        self.table.selectionModel().selectionChanged.connect(self._selected)

        self.detail_title = QLabel("Select an instrument")
        self.detail_title.setObjectName("detailTitle")
        self.detail_body = QLabel("")
        self.detail_body.setWordWrap(True)
        self.alerts, self.alerts_model, _ = make_table(ALERT_COLUMNS)
        self.alerts.doubleClicked.connect(self._open_alert)
        detail = QWidget()
        d = QVBoxLayout(detail)
        d.addWidget(self.detail_title)
        d.addWidget(self.detail_body)
        d.addWidget(QLabel("Alerts for this instrument (double-click to open)"))
        d.addWidget(self.alerts, 1)

        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(Banner("30-day baselines as stored for each instrument. 'Current state' is the "
                                "highest-severity open alert detected in the last 24 hours."))
        layout.addLayout(bar)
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

    def _open_alert(self, index) -> None:
        row = self.alerts_model.row(self.alerts.model().mapToSource(index).row())
        self.ctx.show_alert(row["id"])
