"""
Normality Explorer (architecture Phase C): one instrument's price, volume and
delivery % against its learned baseline bands (baseline ± 2 scales), its peer
group, and today's residuals. All numbers come from the stored residuals
table; nothing is computed for display only.
"""
from __future__ import annotations

import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout

from desktop.views.base import BaseView
from desktop.widgets.common import make_table

RESIDUAL_COLUMNS = [
    ("feature", "Feature", "text"),
    ("value", "Today", "float"),
    ("baseline", "Baseline", "float"),
    ("scale", "Scale", "float"),
    ("z", "z vs own baseline", "float"),
    ("peer_z", "z vs peers", "float"),
]


def _explore(symbol: str) -> dict:
    from app.platform.profile import get_platform
    from app.services.normality_service import explorer_data
    return explorer_data(get_platform(), symbol)


def _learn() -> dict:
    from datetime import date

    from app.platform.profile import get_platform
    from app.services.normality_service import run_normality
    p = get_platform()
    return run_normality(p, date(2000, 1, 1), p.clock.today_ist())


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
        title = QLabel("Normality Explorer")
        title.setObjectName("viewTitle")
        self.symbol = QLineEdit()
        self.symbol.setPlaceholderText("Symbol, e.g. RELIANCE")
        self.symbol.returnPressed.connect(self.refresh)
        show = QPushButton("Show")
        show.clicked.connect(self.refresh)
        self.learn_btn = QPushButton("Learn new days")
        self.learn_btn.setToolTip("Runs the L1 normality models on stored days that passed the quality gate.")
        self.learn_btn.clicked.connect(self.learn)
        head = QHBoxLayout()
        for w in (title, self.symbol, show):
            head.addWidget(w)
        head.addStretch(1)
        head.addWidget(self.learn_btn)

        self.info = QLabel("Pick an instrument. Bands are the learned baseline ± 2 scales.")
        self.info.setWordWrap(True)
        self.plots = {}
        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addWidget(self.info)
        for key, label in (("price", "Close price"), ("volume", "Volume (shares)"), ("delivery", "Delivery %")):
            p = pg.PlotWidget(background="#14171c")
            p.setTitle(label, color="#c9d1d9")
            p.setMinimumHeight(120)
            layout.addWidget(p, 1)
            self.plots[key] = p
        self.peers = QLabel("")
        self.peers.setWordWrap(True)
        layout.addWidget(self.peers)
        self.table, self.model, _ = make_table(RESIDUAL_COLUMNS)
        layout.addWidget(self.table, 1)
        self.tables = [("Today's residuals", self.table)]
        self.data: dict = {}

    def refresh(self) -> None:
        sym = self.symbol.text().strip()
        if sym:
            self.run(lambda: _explore(sym), self._loaded)

    def learn(self) -> None:
        self.learn_btn.setEnabled(False)
        self.run(_learn, self._learned)

    def _learned(self, out: dict) -> None:
        self.learn_btn.setEnabled(True)
        self.info.setText(f"Learned {out['days_learned']} new day(s); models now up to "
                          f"{out['last_day'] or 'no day yet'} ({out['seconds']} s).")
        self.refresh()

    def _loaded(self, d: dict) -> None:
        import pyqtgraph as pg

        self.data = d
        for p in self.plots.values():
            p.clear()
        if not d.get("found"):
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
        self._draw("price", x, d["close"], price_lo, price_hi, pg)
        self._draw("volume", x, *bands(s["log_volume"]["value"], s["log_volume"]["mu"], s["log_volume"]["scale"],
                                       math.exp), pg=pg)
        self._draw("delivery", x, *bands(s["delivery_pct"]["value"], s["delivery_pct"]["mu"],
                                         s["delivery_pct"]["scale"]), pg=pg)
        self.model.set_rows(lt["residuals"])

    def _draw(self, key, x, line, lo, hi, pg):
        plot = self.plots[key]
        nan = float("nan")
        fix = lambda v: [nan if a is None else a for a in v]
        plot.plot(x, fix(lo), pen=pg.mkPen("#6e7681", width=1, style=Qt.PenStyle.DashLine), connect="finite")
        plot.plot(x, fix(hi), pen=pg.mkPen("#6e7681", width=1, style=Qt.PenStyle.DashLine), connect="finite")
        plot.plot(x, fix(line), pen=pg.mkPen("#4f9cf9", width=2), connect="finite")
