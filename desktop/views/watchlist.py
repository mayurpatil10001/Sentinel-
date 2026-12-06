"""
Watchlist: live Fyers quotes, the scan watchlist with Scan now and the
per-symbol results of the last scan, and the instruments table (filters).
"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from app.services import instruments_service, live_service, scan_service
from desktop.views.base import BaseView
from desktop.widgets.common import make_table
from desktop.widgets.components import InfoBanner, card

QUOTE_COLUMNS = [
    ("name", "Scrip", "text"),
    ("ltp", "LTP", "float3"),
    ("change_pct", "Change %", "pct"),
    ("intraday", "Intraday", "spark"),
    ("prev_close", "Prev close", "float3"),
    ("bid", "Best bid", "float3"),
    ("ask", "Best ask", "float3"),
    ("volume", "Volume", "int"),
    ("status", "Status", "status"),
]
RESULT_COLUMNS = [
    ("symbol", "Symbol", "text"),
    ("pattern", "Pattern", "text"),
    ("severity", "Severity", "severity"),
    ("score", "Rule Score", "float3"),
    ("event_date", "Event date", "text"),
    ("outcome", "Queue", "text"),
    ("explanation_short", "Why", "text"),
]
ADDED_COLUMNS = [("symbol", "Stock", "text"), ("source_text", "Source", "text"), ("added_by", "Added by", "text"), ("added_at", "Added (UTC)", "text")]
INSTRUMENT_COLUMNS = [
    ("symbol", "Symbol", "text"),
    ("exchange", "Exchange", "text"),
    ("instrument_type", "Asset class", "text"),
    ("underlying_symbol", "Underlying", "text"),
    ("avg_daily_volume_30d", "30D avg volume", "int"),
    ("avg_daily_turnover_30d", "Avg daily turnover", "money"),
    ("state", "Surveillance status", "text"),
    ("open_alert_count", "Active signals", "int"),
    ("scanned", "In scan watchlist", "text"),
]
QUOTE_REFRESH_MS = 15_000


def short_name(fyers_symbol: str) -> str:
    names = {"NSE:NIFTY50-INDEX": "NIFTY 50", "NSE:NIFTYBANK-INDEX": "NIFTY BANK"}
    return names.get(fyers_symbol) or fyers_symbol.split(":")[-1].removesuffix("-EQ")


def scan_result_rows(result: dict) -> list:
    return [
        {**d, "outcome": "new alert" if d.get("new_alert") else "already in queue"}
        for d in result.get("detections") or []
    ]


STATUS_TEXT = {"ok": "live", "not_connected": "not connected", "unavailable": "not integrated", "error": "error"}
FLASH_MS = 400


class WatchlistView(BaseView):
    key = "watchlist"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self._ticks: dict = {}          # symbol -> LTPs seen this session (the intraday sparkline)

        # Live quotes
        self.quote_status = QLabel("")
        self.quote_status.setObjectName("muted")
        self.quote_status.setWordWrap(True)
        self.quote_login = QPushButton("Login to Fyers…")
        self.quote_login.setObjectName("primary")
        self.quote_login.clicked.connect(self.ctx.open_fyers_login)
        self.quote_refresh = QPushButton("↻ Refresh live ticks")
        self.quote_refresh.clicked.connect(self.refresh_quotes)
        quotes_card, ql = card("Live quotes", hint="refreshes every 15 s while this screen is open")
        qbar = QHBoxLayout()
        qbar.addWidget(self.quote_status, 1)
        qbar.addWidget(self.quote_login)
        qbar.addWidget(self.quote_refresh)
        ql.addLayout(qbar)
        self.quotes, self.quotes_model, _ = make_table(QUOTE_COLUMNS, empty_text="No quotes yet.")
        self.quotes.setMinimumHeight(180)
        ql.addWidget(self.quotes, 1)

        # Scan
        self.scan_button = QPushButton("▶ Scan now")
        self.scan_button.setObjectName("primary")
        self.scan_button.clicked.connect(self.ctx.scan_now)
        self.scan_status = QLabel("Not scanned in this session.")
        self.scan_status.setObjectName("muted")
        self.scan_status.setWordWrap(True)
        scan_card, sl = card("Scan", hint=f"{len(scan_service.SCAN_WATCHLIST)} symbols in the scan watchlist · "
                                         f"Scan now covers the first {ctx.SCAN_LIMIT}")
        sbar = QHBoxLayout()
        sbar.addWidget(self.scan_status, 1)
        sbar.addWidget(self.scan_button)
        sl.addLayout(sbar)
        self.results, self.results_model, _ = make_table(
            RESULT_COLUMNS, empty_text="No scan results in this session — press Scan now.")
        self.results.setMinimumHeight(140)
        sl.addWidget(self.results, 1)

        # Stocks added from Risk Forecast (hidden while there are none)
        self.added_box = QWidget()
        self.added_box.setObjectName("clear")
        al = QVBoxLayout(self.added_box)
        al.setContentsMargins(0, 0, 0, 0)
        abar = QHBoxLayout()
        abar.addWidget(QLabel("Added from Risk Forecast, scanned every time"), 1)
        self.remove_added = QPushButton("Remove")
        self.remove_added.setEnabled(False)
        self.remove_added.clicked.connect(self.remove_stock)
        abar.addWidget(self.remove_added)
        al.addLayout(abar)
        self.added, self.added_model, self.added_proxy = make_table(ADDED_COLUMNS, empty_text="None.")
        self.added.setMinimumHeight(110)
        self.added.selectionModel().selectionChanged.connect(
            lambda *_: self.remove_added.setEnabled(bool(self.added.selectionModel().selectedRows())))
        al.addWidget(self.added)
        self.added_box.hide()
        sl.addWidget(self.added_box)

        # Instruments
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search symbol, exchange or asset class")
        self.state_filter = QComboBox()
        self.state_filter.addItems(["All states", "critical", "high", "medium", "low", "Clean"])
        self.asset_filter = QComboBox()
        self.asset_filter.addItems(["All asset classes", "equity", "index", "future", "option", "penny_stock"])
        refresh = QPushButton("↻ Refresh")
        refresh.clicked.connect(self.refresh)
        self.search.textChanged.connect(self.apply_filters)
        self.state_filter.currentIndexChanged.connect(self.apply_filters)
        self.asset_filter.currentIndexChanged.connect(self.apply_filters)
        inst_card, il = card("Instruments")
        ibar = QHBoxLayout()
        ibar.addWidget(self.search, 2)
        ibar.addWidget(self.state_filter)
        ibar.addWidget(self.asset_filter)
        ibar.addWidget(refresh)
        il.addLayout(ibar)
        self.instruments, self.inst_model, self.inst_proxy = make_table(
            INSTRUMENT_COLUMNS, empty_text="No instruments match these filters.")
        self.instruments.setMinimumHeight(180)
        il.addWidget(self.instruments, 1)
        self.tables = [("Live quotes", self.quotes), ("Scan results", self.results),
                       ("Instruments", self.instruments)]

        # Like the HTML (15 s): refresh live quotes only while this screen is visible.
        self._quote_timer = QTimer(self)
        self._quote_timer.timeout.connect(lambda: self.isVisible() and self.refresh_quotes())
        self._quote_timer.start(QUOTE_REFRESH_MS)

        top = QHBoxLayout()
        top.setSpacing(16)
        top.addWidget(quotes_card, 3)
        top.addWidget(scan_card, 2)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(14)
        layout.addWidget(InfoBanner("Scan results are statistical outliers for review, not findings of manipulation."))
        layout.addLayout(top, 3)
        layout.addWidget(inst_card, 3)

    def refresh(self) -> None:
        self.load(scan_service.forecast_stocks, on_result=self._added)
        self.load(lambda db: (instruments_service.list_instruments(db), {s for s, _ in scan_service.scan_list(db)}), on_result=self._instruments)
        self.refresh_quotes()

    def _added(self, rows: list) -> None:
        self.added_model.set_rows([{**r, "source_text": f"source: {r['source']}"} for r in rows])
        self.added_box.setVisible(bool(rows))
        self.remove_added.setEnabled(False)

    def remove_stock(self) -> None:
        rows = self.added.selectionModel().selectedRows()
        if rows:
            who = (self.ctx.settings.reviewer_name or "").strip() or "desktop analyst"
            self.load(scan_service.remove_forecast_stock, self.added_proxy.source_row(rows[0].row())["symbol"], who, on_result=lambda _: self.refresh())

    def refresh_quotes(self) -> None:
        self.run(live_service.watchlist, self._quotes)

    def _quotes(self, res: dict) -> None:
        prev = {r.get("symbol"): r.get("ltp") for r in self.quotes_model.rows}
        status = STATUS_TEXT.get(res.get("status"), res.get("status") or "")
        rows, flashed = [], False
        for q in res.get("quotes") or []:
            sym, ltp = q.get("symbol", ""), q.get("ltp")
            row = {**q, "name": short_name(sym), "status": status}
            if ltp is not None:
                ticks = self._ticks.setdefault(sym, [])
                ticks.append(ltp)
                del ticks[:-120]
                old = prev.get(sym)
                if old is not None and ltp != old:
                    row["_flash_ltp"] = "up" if ltp > old else "down"
                    flashed = True
            row["intraday"] = list(self._ticks.get(sym, []))
            row["_tip_intraday"] = "LTP at each refresh since the app opened (this session only)"
            rows.append(row)
        self.quotes_model.set_rows(rows)
        if flashed:
            QTimer.singleShot(FLASH_MS, self._clear_flash)
        connected = res.get("status") == "ok"
        message = f"live · {res.get('source') or 'Fyers API v3'}" if connected else (res.get("message") or res.get("status", ""))
        self.quote_status.setText(message if len(message) <= 90 else message[:87] + "…")
        self.quote_status.setToolTip(message)
        self.quote_login.setVisible(not connected)

    def _clear_flash(self) -> None:
        for r in self.quotes_model.rows:
            r.pop("_flash_ltp", None)
        self.quotes.viewport().update()

    def _instruments(self, found: tuple) -> None:
        items, scanned = found
        rows = []
        for i in items:
            r = i.model_dump()
            r["state"] = r["last_alert_severity"] or "Clean"
            r["scanned"] = "yes" if r["symbol"] in scanned else "no"
            rows.append(r)
        self.inst_model.set_rows(rows)
        self.apply_filters()

    def apply_filters(self) -> None:
        q = self.search.text().strip().lower()
        state = self.state_filter.currentText() if self.state_filter.currentIndex() > 0 else ""
        asset = self.asset_filter.currentText() if self.asset_filter.currentIndex() > 0 else ""
        self.inst_proxy.set_predicate(lambda r: (
            (not q or q in (r["symbol"] + r["exchange"] + (r["instrument_type"] or "")).lower())
            and (not state or r["state"] == state)
            and (not asset or asset in (r["instrument_type"] or "").lower())
        ))

    # called by MainWindow after a scan
    def set_scan_running(self, running: bool, wait_s: int = 0) -> None:
        self.scan_button.setEnabled(not running and not wait_s)
        self.scan_button.setText("⏳ Scanning…" if running else f"Scan again in {wait_s} s" if wait_s else "▶ Scan now")

    def set_scan_result(self, result: dict) -> None:
        self.scan_status.setText(scan_summary(result))
        self.results_model.set_rows(scan_result_rows(result))


def scan_summary(result: dict) -> str:
    if result.get("status") == "already_running":
        return result.get("message") or "Scan already running"
    if result.get("status") == "error":
        return f"Scan failed: {result.get('error')}"
    if result.get("scan_status") == "failed":
        return f"Scan failed: {result.get('error')}"
    if result.get("scan_status") == "degraded":
        return f"Scan degraded: {result.get('error')} · {result.get('alerts_created', 0)} new alerts"
    if result.get("scan_status") == "skipped" or result.get("error"):
        return f"Scan skipped: {result.get('error')}"
    found = len(result.get("detections") or [])
    return (f"{result.get('symbols_scanned', 0)} symbols scanned · {found} signals · "
            f"{result.get('alerts_created', 0)} new alerts · {result.get('timestamp', '')}")
