"""
Watchlist: live Fyers quotes, the scan watchlist with Scan now and the
per-symbol results of the last scan, and the instruments table (filters).
"""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from app.services import instruments_service, live_service, scan_service
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, make_table

QUOTE_COLUMNS = [
    ("name", "Scrip", "text"),
    ("ltp", "LTP", "float3"),
    ("change_pct", "Change %", "float3"),
    ("prev_close", "Prev close", "float3"),
    ("bid", "Best bid", "float3"),
    ("ask", "Best ask", "float3"),
    ("volume", "Volume", "int"),
    ("source", "Status", "text"),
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
SCANNED = {sym for sym, _ in scan_service.SCAN_WATCHLIST}
QUOTE_REFRESH_MS = 15_000


def short_name(fyers_symbol: str) -> str:
    names = {"NSE:NIFTY50-INDEX": "NIFTY 50", "NSE:NIFTYBANK-INDEX": "NIFTY BANK"}
    return names.get(fyers_symbol) or fyers_symbol.split(":")[-1].removesuffix("-EQ")


def scan_result_rows(result: dict) -> list:
    return [
        {**d, "outcome": "new alert" if d.get("new_alert") else "already in queue"}
        for d in result.get("detections") or []
    ]


class WatchlistView(BaseView):
    key = "watchlist"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("Watchlist")
        title.setObjectName("viewTitle")

        # Live quotes
        self.quote_status = QLabel("")
        self.quote_status.setWordWrap(True)
        self.quote_login = QPushButton("Login to Fyers…")
        self.quote_login.clicked.connect(self.ctx.open_fyers_login)
        self.quote_refresh = QPushButton("↻ Refresh live ticks")
        self.quote_refresh.clicked.connect(self.refresh_quotes)
        qbar = QHBoxLayout()
        qbar.addWidget(QLabel("Fyers live quotes"))
        qbar.addWidget(self.quote_status, 1)
        qbar.addWidget(self.quote_login)
        qbar.addWidget(self.quote_refresh)
        self.quotes, self.quotes_model, _ = make_table(QUOTE_COLUMNS)

        # Scan
        self.scan_button = QPushButton("▶ Scan now")
        self.scan_button.clicked.connect(self.ctx.scan_now)
        self.scan_status = QLabel("Not scanned in this session.")
        self.scan_status.setWordWrap(True)
        sbar = QHBoxLayout()
        scope = QLabel(f"Scan watchlist: {len(scan_service.SCAN_WATCHLIST)} symbols "
                       f"(Scan now covers the first {ctx.SCAN_LIMIT})")
        scope.setWordWrap(True)
        sbar.addWidget(scope, 1)
        sbar.addWidget(self.scan_status, 1)
        sbar.addWidget(self.scan_button)
        self.results, self.results_model, _ = make_table(RESULT_COLUMNS)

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
        ibar = QHBoxLayout()
        ibar.addWidget(self.search, 2)
        ibar.addWidget(self.state_filter)
        ibar.addWidget(self.asset_filter)
        ibar.addWidget(refresh)
        self.instruments, self.inst_model, self.inst_proxy = make_table(INSTRUMENT_COLUMNS)
        self.tables = [("Live quotes", self.quotes), ("Scan results", self.results),
                       ("Instruments", self.instruments)]

        # Like the HTML (15 s): refresh live quotes only while this screen is visible.
        self._quote_timer = QTimer(self)
        self._quote_timer.timeout.connect(lambda: self.isVisible() and self.refresh_quotes())
        self._quote_timer.start(QUOTE_REFRESH_MS)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addLayout(qbar)
        layout.addWidget(self.quotes, 2)
        layout.addLayout(sbar)
        layout.addWidget(Banner("Scan results are statistical outliers for review, not findings of manipulation."))
        layout.addWidget(self.results, 2)
        layout.addLayout(ibar)
        layout.addWidget(self.instruments, 3)

    def refresh(self) -> None:
        self.load(instruments_service.list_instruments, on_result=self._instruments)
        self.refresh_quotes()

    def refresh_quotes(self) -> None:
        self.run(live_service.watchlist, self._quotes)

    def _quotes(self, res: dict) -> None:
        rows = [{**q, "name": short_name(q.get("symbol", ""))} for q in res.get("quotes") or []]
        self.quotes_model.set_rows(rows)
        connected = res.get("status") == "ok"
        message = "live" if connected else (res.get("message") or res.get("status", ""))
        self.quote_status.setText(message if len(message) <= 90 else message[:87] + "…")
        self.quote_status.setToolTip(message)
        self.quote_login.setVisible(not connected)

    def _instruments(self, items: list) -> None:
        rows = []
        for i in items:
            r = i.model_dump()
            r["state"] = r["last_alert_severity"] or "Clean"
            r["scanned"] = "yes" if r["symbol"] in SCANNED else "no"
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
    def set_scan_running(self, running: bool) -> None:
        self.scan_button.setEnabled(not running)
        self.scan_button.setText("⏳ Scanning…" if running else "▶ Scan now")

    def set_scan_result(self, result: dict) -> None:
        self.scan_status.setText(scan_summary(result))
        self.results_model.set_rows(scan_result_rows(result))


def scan_summary(result: dict) -> str:
    if result.get("status") == "already_running":
        return result.get("message") or "Scan already running"
    if result.get("status") == "error":
        return f"Scan failed: {result.get('error')}"
    if result.get("scan_status") == "skipped" or result.get("error"):
        return f"Scan skipped: {result.get('error')}"
    found = len(result.get("detections") or [])
    return (f"{result.get('symbols_scanned', 0)} symbols scanned · {found} signals · "
            f"{result.get('alerts_created', 0)} new alerts · {result.get('timestamp', '')}")
