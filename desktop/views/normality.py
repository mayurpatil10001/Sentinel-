"""
Normality Explorer (architecture Phase C): one instrument's price, volume and
delivery % against its learned baseline bands (baseline ± 2 scales), its peer
group, and today's residuals. All numbers come from the stored residuals
table; nothing is computed for display only.
"""
from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton

from desktop import theme
from desktop.views.base import BaseView
from desktop.widgets.common import make_table
from desktop.widgets.components import EvidenceChart, card, titled_card

RESIDUAL_COLUMNS = [
    ("feature", "Feature", "text"),
    ("value", "Today", "float3"),
    ("baseline", "Baseline", "float3"),
    ("scale", "Scale", "float3"),
    ("z", "z vs own baseline", "z"),
    ("peer_z", "z vs peers", "z"),
]


def _explore(symbol: str) -> dict:
    from app.platform.profile import get_platform
    from app.services.normality_service import explorer_data
    return explorer_data(get_platform(), symbol)


def bands(values, mu, scale, transform=lambda v: v, k: float = 2.0):
    """(line, lower, upper) in display units; None where the baseline isn't ready."""
    def t(v):
        return None if v is None or (isinstance(v, float) and math.isnan(v)) else transform(v)
    line = [t(v) for v in values]
    lo = [t(m - k * s) if m is not None and s is not None else None for m, s in zip(mu, scale)]
    hi = [t(m + k * s) if m is not None and s is not None else None for m, s in zip(mu, scale)]
    return line, lo, hi


class NormalityView(BaseView):
    key = "normality"

    def __init__(self, ctx, parent=None):
        import pyqtgraph as pg

        super().__init__(ctx, parent)
        self.symbol = QLineEdit()
        self.symbol.setPlaceholderText("Symbol, e.g. RELIANCE")
        self.symbol.returnPressed.connect(self.refresh)
        show = QPushButton("Show")
        show.setObjectName("primary")
        show.clicked.connect(self.refresh)
        head = QHBoxLayout()
        head.addWidget(self.symbol, 1)
        head.addWidget(show)
        head.addStretch(2)
        self.info = QLabel("Pick an instrument. Bands are the learned baseline ± 2 scales. The models learn "
                           "only in the daily cycle (Daily Briefing → Run daily cycle).")
        self.info.setObjectName("viewSubtitle")
        self.info.setWordWrap(True)
        self.chart = EvidenceChart()
        self.chart.setMinimumHeight(320)
        self.plots = {"price": self.chart.price}
        small = QHBoxLayout()
        small.setSpacing(12)
        for key, label in (("volume", "Volume (shares)"), ("delivery", "Delivery %")):
            p = pg.PlotWidget()
            theme.style_plot(p)
            p.setMenuEnabled(False)
            p.hideButtons()
            small.addWidget(titled_card(label, p, hint="value against its learned baseline ± 2 scales", height=150), 1)
            self.plots[key] = p
        self.peers = QLabel("")
        self.peers.setWordWrap(True)
        self.peers.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        peer_card, pl = card("Peers")
        pl.addWidget(self.peers, 1)
        top = QHBoxLayout()
        top.setSpacing(12)
        top.addWidget(titled_card("Price and volume", self.chart, hint="learned baseline ± 2 scales"), 4)
        top.addWidget(peer_card, 1)
        self.table, self.model, _ = make_table(RESIDUAL_COLUMNS, empty_text="Pick an instrument to see its residuals.")
        layout = self.page()
        layout.addLayout(head)
        layout.addWidget(self.info)
        layout.addLayout(top)
        layout.addLayout(small)
        layout.addWidget(titled_card("Latest residuals", self.table, height=300), 1)
        self.tables = [("Today's residuals", self.table)]
        self.data: dict = {}

    def refresh(self) -> None:
        sym = self.symbol.text().strip()
        if sym:
            self.run(lambda: _explore(sym), self._loaded)

    def _loaded(self, d: dict) -> None:
        import pyqtgraph as pg

        self.data = d
        for p in self.plots.values():
            p.clear()
        if not d.get("found"):
            self.chart.set_series([], None)
            self.info.setText(d.get("message", "No data."))
            self.peers.setText("")
            self.model.set_rows([])
            return
        lt = d["latest"]
        self.info.setText(f"{d['symbol']} — last {len(d['days'])} trading days up to {lt['day']}. "
                          f"Market regime: {lt['regime']}. Calendar: {lt['calendar_key'].replace('_', ' ')}.")
        self.peers.setText("Peer group: " + (", ".join(d["peers"]) + (" …" if d["peer_count"] > len(d["peers"])
                                                                       else "")
                                             if d["peers"] else "none yet (compared with the whole market)"))
        x = list(range(len(d["days"])))
        s = d["series"]
        prev = [None] + d["close"][:-1]
        lr = s["log_return"]
        price_lo = [p * math.exp(m - 2 * sc) if p and m is not None and sc is not None and not math.isnan(m)
                    else None for p, m, sc in zip(prev, lr["mu"], lr["scale"])]
        price_hi = [p * math.exp(m + 2 * sc) if p and m is not None and sc is not None and not math.isnan(m)
                    else None for p, m, sc in zip(prev, lr["mu"], lr["scale"])]
        ok = lambda v: v is not None and not math.isnan(v)
        z = [(v - m) / sc if ok(v) and ok(m) and ok(sc) and sc else None
             for v, m, sc in zip(lr["value"], lr["mu"], lr["scale"])]
        vol = [math.exp(v) if ok(v) else 0.0 for v in s["log_volume"]["value"]]
        self.chart.set_series([{"date": day, "close": c, "volume": v} for day, c, v in zip(d["days"], d["close"], vol)],
                              None, learned=([v if ok(v) else None for v in price_lo],
                                             [v if ok(v) else None for v in price_hi], z))
        self._draw("volume", x, *bands(s["log_volume"]["value"], s["log_volume"]["mu"], s["log_volume"]["scale"],
                                       math.exp), pg=pg)
        self._draw("delivery", x, *bands(s["delivery_pct"]["value"], s["delivery_pct"]["mu"],
                                         s["delivery_pct"]["scale"]), pg=pg)
        self.model.set_rows(lt["residuals"])

    def _draw(self, key, x, line, lo, hi, pg):
        plot = self.plots[key]
        nan = float("nan")
        fix = lambda v: [nan if a is None else a for a in v]
        plot.plot(x, fix(lo), pen=pg.mkPen(theme.color("series.baseline"), width=1, style=Qt.PenStyle.DashLine), connect="finite")
        plot.plot(x, fix(hi), pen=pg.mkPen(theme.color("series.baseline"), width=1, style=Qt.PenStyle.DashLine), connect="finite")
        plot.plot(x, fix(line), pen=pg.mkPen(theme.color("series.teal"), width=2), connect="finite")
