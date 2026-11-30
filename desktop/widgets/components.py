"""
Shared components of the "Analyst Cockpit" design (NIRIKSHAK_UI_REDESIGN.md §6). All colours come from
desktop/theme.py tokens; gold is used only for things the AI learned.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QProgressBar, QPushButton, QSizePolicy,
    QVBoxLayout, QWidget,
)

from desktop import theme


def _repolish(w) -> None:
    w.style().unpolish(w)
    w.style().polish(w)


# ── pills ─────────────────────────────────────────────────────────────────────
def severity_pill(severity: str) -> QLabel:
    p = QLabel(str(severity or "—").upper())
    p.setObjectName("pill")
    p.setProperty("sev", str(severity).lower())
    return p


SOURCE_KIND = {"live_fyers": "live", "eod_history": "eod", "eod_daily": "eod"}
SOURCE_TEXT = {"live_fyers": "live", "eod_history": "eod scan", "eod_daily": "eod daily"}


def source_pill(source: str) -> QLabel:
    """live / eod_daily / synthetic (synthetic in a dashed outline)."""
    p = QLabel(SOURCE_TEXT.get(source, "synthetic" if source not in SOURCE_KIND else source))
    p.setObjectName("pill")
    p.setProperty("src", SOURCE_KIND.get(source, "synthetic"))
    p.setToolTip(f"source: {source}")
    return p


def pill(text: str) -> QLabel:
    p = QLabel(text)
    p.setObjectName("pill")
    return p


def ai_chip(text: str, on_click: Optional[Callable] = None):
    """Gold chip for anything the AI learned (clickable when on_click is given)."""
    if on_click is None:
        c = QLabel(text)
        c.setObjectName("pill")
        c.setProperty("ai", True)
        return c
    b = QPushButton(text)
    b.setObjectName("aiChip")
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(on_click)
    return b


def section_label(text: str, ai: bool = False) -> QLabel:
    lab = QLabel(text.upper())
    lab.setObjectName("sectionLabel")
    if ai:
        lab.setProperty("ai", True)
    return lab


def card(title: Optional[str] = None, ai: bool = False, hint: str = "") -> tuple:
    """A card frame and its body layout: (frame, body_layout)."""
    frame = QFrame()
    frame.setObjectName("aiCard" if ai else "card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(16, 14, 16, 16)
    lay.setSpacing(10)
    if title:
        head = QHBoxLayout()
        t = QLabel(title)
        t.setObjectName("aiTitle" if ai else "cardTitle")
        head.addWidget(t)
        head.addStretch(1)
        if hint:
            h = QLabel(hint)
            h.setObjectName("muted")
            head.addWidget(h)
        lay.addLayout(head)
    return frame, lay


# ── small charts ──────────────────────────────────────────────────────────────
class Sparkline(QWidget):
    """A tiny line chart (no axes). Empty values draw nothing — never a fake line."""

    def __init__(self, values: Sequence[float] = (), token: str = "series.teal", height: int = 28, parent=None):
        super().__init__(parent)
        self.values, self.token = list(values), token
        self.setMinimumHeight(height)
        self.setMaximumHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_values(self, values: Sequence[float]) -> None:
        self.values = [float(v) for v in values if v is not None]
        self.update()

    def paintEvent(self, _e) -> None:
        v = self.values
        if len(v) < 2:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        lo, hi = min(v), max(v)
        span = (hi - lo) or 1.0
        w, h = self.width() - 2, self.height() - 4
        pts = [QPointF(1 + w * i / (len(v) - 1), 2 + h * (1 - (x - lo) / span)) for i, x in enumerate(v)]
        path = QPainterPath(pts[0])
        for q in pts[1:]:
            path.lineTo(q)
        fill = QPainterPath(path)
        fill.lineTo(pts[-1].x(), self.height())
        fill.lineTo(pts[0].x(), self.height())
        p.fillPath(fill, theme.color(self.token, 12))
        pen = QPen(theme.color(self.token))
        pen.setWidthF(1.6)
        p.setPen(pen)
        p.drawPath(path)
        p.end()


class SeverityMixBar(QWidget):
    """A thin stacked bar of open alerts by severity (critical → low)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.counts = {}
        self.setFixedHeight(6)

    def set_counts(self, counts: dict) -> None:
        self.counts = counts
        self.setToolTip(" · ".join(f"{n} {s}" for s, n in counts.items()))
        self.update()

    def paintEvent(self, _e) -> None:
        total = sum(self.counts.values())
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.color("bg.raised"))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 3, 3)
        x = 0.0
        for sev in ("critical", "high", "medium", "low"):
            n = self.counts.get(sev, 0)
            if not n or not total:
                continue
            w = self.width() * n / total
            p.setBrush(theme.color(theme.severity_token(sev)))
            p.drawRect(QRectF(x, 0, w, self.height()))
            x += w
        p.end()


class ProgressRing(QWidget):
    """A ring 0–1 with an optional label inside ("0 / 5"): gold when it measures AI readiness, teal otherwise.
    The track is drawn in the ring's own colour, faint, so an empty ring still reads as a ring."""

    def __init__(self, ai: bool = False, size: int = 44, parent=None):
        super().__init__(parent)
        self.frac, self.ai, self.label = 0.0, ai, ""
        self.setFixedSize(size, size)

    def set_fraction(self, frac: float, label: str = "") -> None:
        self.frac = max(0.0, min(1.0, float(frac)))
        self.label = label
        self.update()

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(4, 4, self.width() - 8, self.height() - 8)
        tok = "ai.gold" if self.ai else "accent.teal"
        pen = QPen(theme.color(tok, 22))
        pen.setWidthF(5)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.drawArc(r, 0, 360 * 16)
        if self.frac > 0:
            pen.setColor(theme.color(tok))
            p.setPen(pen)
            p.drawArc(r, 90 * 16, int(-360 * 16 * self.frac))
        if self.label:
            p.setPen(theme.color(tok))
            p.setFont(theme.mono(10, 600))
            p.drawText(self.rect(), Qt.AlignCenter, self.label)
        p.end()


def progress_bar(value: int, maximum: int, ai: bool = False, height: int = 8) -> QProgressBar:
    """Gold when it measures AI readiness, teal for anything else."""
    b = QProgressBar()
    b.setRange(0, max(1, maximum))
    b.setValue(min(value, maximum))
    b.setTextVisible(False)
    b.setFixedHeight(height)
    if ai:
        b.setProperty("ai", True)
    return b


# ── KPI tile ──────────────────────────────────────────────────────────────────
class KpiTile(QFrame):
    """Label, big number, unit, delta vs yesterday (▲/▼), optional 7-day sparkline; click opens a screen."""

    def __init__(self, label: str, ai: bool = False, on_click: Optional[Callable] = None, tip: str = "",
                 parent=None):
        super().__init__(parent)
        self.setObjectName("kpi")
        if ai:
            self.setProperty("ai", True)
        self._click = on_click
        if on_click:
            self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(tip)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(4)
        self.label = QLabel(label.upper())
        self.label.setObjectName("kpiLabel")
        row = QHBoxLayout()
        row.setSpacing(8)
        self.value = QLabel("—")
        self.value.setObjectName("kpiValue")
        if ai:
            self.value.setProperty("ai", True)
        self.unit = QLabel("")
        self.unit.setObjectName("kpiUnit")
        row.addWidget(self.value, 0, Qt.AlignBottom)
        row.addWidget(self.unit, 0, Qt.AlignBottom)
        row.addStretch(1)
        self.extra = QHBoxLayout()           # ring / pills on the right of the number
        row.addLayout(self.extra)
        self.sub = QLabel("")
        self.sub.setObjectName("kpiUnit")
        self.sub.setWordWrap(True)
        self.delta = QLabel("")
        self.spark = Sparkline(token="series.gold" if ai else "series.teal", height=24)
        self.spark.hide()
        self.below = QVBoxLayout()           # micro-bars etc.
        lay.addWidget(self.label)
        lay.addLayout(row)
        lay.addLayout(self.below)
        lay.addWidget(self.sub)
        lay.addWidget(self.delta)
        lay.addWidget(self.spark)
        lay.addStretch(1)

    def set(self, value, unit: str = "", sub: str = "") -> None:
        self.value.setText(str(value))
        self.unit.setText(unit)
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))

    def set_delta(self, delta: Optional[float], fmt: str = "{:+,.0f}", suffix: str = " vs yesterday") -> None:
        if delta is None:
            self.delta.setText("")
            self.delta.hide()
            return
        up = delta >= 0
        self.delta.setText(("▲ " if up else "▼ ") + fmt.format(delta) + suffix)
        self.delta.setObjectName("deltaUp" if up else "deltaDown")
        _repolish(self.delta)
        self.delta.show()

    def set_spark(self, values: Sequence[float]) -> None:
        self.spark.set_values(values)
        self.spark.setVisible(len(self.spark.values) >= 2)

    def mousePressEvent(self, event) -> None:
        if self._click and event.button() == Qt.LeftButton:
            self._click()
        super().mousePressEvent(event)


# ── empty states, banners, toasts ─────────────────────────────────────────────
class EmptyState(QFrame):
    """An icon, one sentence, and one action button — what to do next."""

    def __init__(self, text: str, action: str = "", on_action: Optional[Callable] = None, icon: str = "info",
                 ai: bool = False, parent=None):
        super().__init__(parent)
        self.setObjectName("emptyState")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 24, 16, 24)
        lay.setSpacing(12)
        lay.addStretch(1)
        ic = QLabel()
        ic.setPixmap(theme.icon(icon, "ai.gold" if ai else "text.muted", 28).pixmap(28, 28))
        ic.setAlignment(Qt.AlignCenter)
        self.text = QLabel(text)
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setWordWrap(True)
        lay.addWidget(ic)
        lay.addWidget(self.text)
        self.button = None
        if action:
            self.button = QPushButton(action)
            self.button.setObjectName("primary")
            if on_action:
                self.button.clicked.connect(on_action)
            lay.addWidget(self.button, 0, Qt.AlignCenter)
        lay.addStretch(1)

    def set_text(self, text: str) -> None:
        self.text.setText(text)


class InfoBanner(QFrame):
    """Honesty disclaimer: subtle info-blue background and an ⓘ icon; the text itself never changes."""

    def __init__(self, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("infoBanner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(theme.icon("info", "info.blue", 16).pixmap(16, 16))
        self.label = QLabel(text)
        self.label.setWordWrap(True)
        lay.addWidget(ic, 0, Qt.AlignTop)
        lay.addWidget(self.label, 1)

    def text(self) -> str:
        return self.label.text()


class Toast(QFrame):
    """Bottom-right notice for 3 s; gold for AI feedback."""

    def __init__(self, parent: QWidget, text: str, ai: bool = False, ms: int = 3000):
        super().__init__(parent)
        self.setObjectName("toast")
        if ai:
            self.setProperty("ai", True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        ic = QLabel()
        ic.setPixmap(theme.icon("sparkles" if ai else "circle-check", "ai.gold" if ai else "accent.teal", 16)
                     .pixmap(16, 16))
        self.label = QLabel(text)
        lay.addWidget(ic)
        lay.addWidget(self.label)
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        QTimer.singleShot(ms, self.close)

    def _place(self) -> None:
        par = self.parentWidget()
        self.move(par.width() - self.width() - 24, par.height() - self.height() - 40)


def toast(parent: QWidget, text: str, ai: bool = False) -> "Toast":
    return Toast(parent.window(), text, ai)


def fade_in(widget: QWidget, ms: int = 140) -> None:
    """Opacity fade for page switches (off with Settings → Reduce motion)."""
    if theme.reduce_motion:
        return
    from PySide6.QtCore import QPropertyAnimation
    eff = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(eff)
    anim = QPropertyAnimation(eff, b"opacity", widget)
    anim.setDuration(ms)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.finished.connect(lambda: widget.setGraphicsEffect(None))
    anim.start()
    widget._fade = anim          # keep a reference until it finishes


# ── segmented control ─────────────────────────────────────────────────────────
class Segmented(QWidget):
    """Two or more mutually exclusive options as joined buttons; emits the chosen data via on_change."""

    def __init__(self, options: Sequence[tuple], on_change: Callable, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.buttons = {}
        for i, (data, text) in enumerate(options):
            b = QPushButton(text)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setChecked(i == 0)
            self.group.addButton(b)
            b.clicked.connect(lambda _=False, d=data: on_change(d))
            lay.addWidget(b)
            self.buttons[data] = b

    def current(self):
        return next(d for d, b in self.buttons.items() if b.isChecked())


# ── evidence chart ────────────────────────────────────────────────────────────
class EvidenceChart(QWidget):
    """
    60 trading days of price with volume underneath: teal baseline band (rolling 20-day mean ± 2 sd of the close),
    a vertical marker on the event date, an optional peer-median line, and a crosshair readout (date, close,
    volume, z vs baseline). Shows an EmptyState instead of empty axes.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        import pyqtgraph as pg
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.readout = QLabel("")
        self.readout.setObjectName("muted")
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground(theme.color("bg.card"))      # same surface as the card: no separate plot box
        self.price = self.glw.addPlot(row=0, col=0)
        self.volume = self.glw.addPlot(row=1, col=0)
        self.glw.ci.layout.setRowStretchFactor(0, 3)
        self.glw.ci.layout.setRowStretchFactor(1, 1)
        self.volume.setMinimumHeight(70)                       # volume bars stay readable on short windows
        self.volume.setXLink(self.price)
        for plot in (self.price, self.volume):
            plot.setMenuEnabled(False)
            plot.setMouseEnabled(x=False, y=False)
            plot.hideButtons()
            for ax in ("left", "bottom"):
                a = plot.getAxis(ax)
                a.setTextPen(theme.color("text.muted"))
                a.setPen(theme.color("border.default"))
                a.setStyle(tickFont=theme.ui(10))
            plot.showGrid(x=False, y=True, alpha=0.15)
        self.price.getAxis("bottom").setStyle(showValues=False)
        self.volume.getAxis("left").setStyle(showValues=False)     # exact volume is in the hover readout
        self.volume.getAxis("left").setWidth(self.price.getAxis("left").width())
        self.empty = EmptyState("No price history stored for this instrument yet — run the end-of-day backfill "
                                "(Sources) to see the 60 days around the event.", icon="chart-candlestick")
        lay.addWidget(self.readout)
        lay.addWidget(self.glw, 1)
        lay.addWidget(self.empty, 1)
        self.days: list = []
        self.setMinimumHeight(220)
        self.set_series([], None)
        self.proxy = pg.SignalProxy(self.price.scene().sigMouseMoved, rateLimit=30, slot=self._hover)

    def set_series(self, rows: list, event_date: Optional[str], peer_median: Optional[list] = None) -> None:
        """rows: [{"date": "YYYY-MM-DD", "close": float, "volume": float}, …] oldest first (≤ 60)."""
        import numpy as np
        import pyqtgraph as pg
        self.price.clear()
        self.volume.clear()
        self.days = rows[-60:]
        has = len(self.days) >= 2
        self.glw.setVisible(has)
        self.empty.setVisible(not has)
        self.readout.setVisible(has)
        if not has:
            return
        x = np.arange(len(self.days))
        close = np.array([float(r["close"]) for r in self.days])
        vol = np.array([float(r.get("volume") or 0) for r in self.days])
        s = pd_rolling(close, 20)
        mu, sd = s
        upper = pg.PlotDataItem(x, mu + 2 * sd, pen=None)
        lower = pg.PlotDataItem(x, mu - 2 * sd, pen=None)
        self.price.addItem(upper)
        self.price.addItem(lower)
        self.price.addItem(pg.FillBetweenItem(upper, lower, brush=theme.color("accent.teal", 12)))
        self.price.plot(x, close, pen=pg.mkPen(theme.color("text.primary"), width=1.6))
        if peer_median:
            self.price.plot(x[-len(peer_median):], peer_median, pen=pg.mkPen(theme.color(theme.series(2)), width=1,
                                                                            style=Qt.DashLine))
        self.volume.addItem(pg.BarGraphItem(x=x, height=vol, width=0.7, brush=theme.color("series.blue", 55), pen=None))
        if event_date:
            idx = next((i for i, r in enumerate(self.days) if str(r["date"]) == str(event_date)), None)
            if idx is not None:
                for plot in (self.price, self.volume):
                    plot.addItem(pg.InfiniteLine(idx, angle=90, pen=pg.mkPen(theme.color("accent.teal"), width=1,
                                                                             style=Qt.DashLine)))
        step = max(1, len(x) // 6)
        self.volume.getAxis("bottom").setTicks([[(i, str(self.days[i]["date"])[5:]) for i in range(0, len(x), step)]])
        pad = (close.max() - close.min()) * 0.08 or close.max() * 0.02 or 1
        self.price.setYRange(min(close.min(), np.nanmin(mu - 2 * sd)) - pad, max(close.max(), np.nanmax(mu + 2 * sd)) + pad,
                             padding=0)
        self.price.setXRange(-0.5, len(x) - 0.5, padding=0)
        self.volume.setYRange(0, max(vol.max(), 1) * 1.1, padding=0)
        self._mu, self._sd, self._close, self._vol = mu, sd, close, vol
        self.readout.setText("Hover the chart for date, close, volume and z vs baseline.")

    def _hover(self, evt) -> None:
        if not self.days:
            return
        pos = evt[0]
        if not self.price.sceneBoundingRect().contains(pos):
            return
        i = int(round(self.price.vb.mapSceneToView(pos).x()))
        if 0 <= i < len(self.days):
            sd = self._sd[i]
            z = (self._close[i] - self._mu[i]) / sd if sd and sd == sd else float("nan")
            self.readout.setText(f"{self.days[i]['date']}  ·  close {self._close[i]:,.2f}  ·  volume "
                                 f"{self._vol[i]:,.0f}  ·  z vs 20-day baseline {z:+.1f}")


def pd_rolling(values, window: int):
    """Rolling mean / sd that starts from the first value (expanding until `window` points exist)."""
    import numpy as np
    mu = np.empty(len(values))
    sd = np.empty(len(values))
    for i in range(len(values)):
        w = values[max(0, i - window + 1): i + 1]
        mu[i] = w.mean()
        sd[i] = w.std(ddof=1) if len(w) > 1 else 0.0
    return mu, sd
