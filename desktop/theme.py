"""
NIRIKSHAK theme ("Analyst Cockpit", NIRIKSHAK_UI_REDESIGN.md §2–4) — the ONLY place in desktop/ where colour
values are written (tests/test_theme_tokens.py enforces it). Everything else asks this module:

  color(token) → QColor        css(token) → "#RRGGBB"        rgba(token, pct) → "rgba(r, g, b, a)"
  qss() → the application stylesheet, generated from the tokens
  apply(app) → fonts + stylesheet + pyqtgraph defaults        icon(name, token) → a recoloured Lucide icon

Colour carries meaning only: teal = interaction, gold = anything the AI learned, severity colours = severity.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from PySide6.QtGui import QColor

RESOURCES = Path(__file__).resolve().parent / "resources"

TOKENS = {
    # surfaces
    "bg.app": "#050608", "bg.sidebar": "#07080B", "bg.card": "#0D0F13", "bg.raised": "#14171D",
    "bg.selected": "#0F2A2B", "border.default": "#1F242C", "border.subtle": "#15191F",
    # text
    "text.primary": "#EDEFF3", "text.secondary": "#9AA3B2", "text.muted": "#646D7C", "text.inverse": "#050608",
    # brand and meaning
    "accent.teal": "#2EC4B6", "accent.teal.hover": "#45D6C8", "accent.teal.pressed": "#22A094",
    "ai.gold": "#C9A86A", "info.blue": "#5B9CFF", "warn.amber": "#F2C94C",
    # severity
    "sev.critical": "#F0506E", "sev.high": "#F5873B", "sev.medium": "#F2C94C", "sev.low": "#56CCF2",
    # market direction
    "mkt.up": "#34D399", "mkt.down": "#F87171",
    # chart series (in order) and grid
    "series.teal": "#2EC4B6", "series.blue": "#5B9CFF", "series.violet": "#A78BFA", "series.gold": "#C9A86A",
    "series.pink": "#F472B6", "series.baseline": "#4B5873",
}
SERIES = ("series.teal", "series.blue", "series.violet", "series.gold", "series.pink", "series.baseline")
SEVERITY = {"critical": "sev.critical", "high": "sev.high", "medium": "sev.medium", "low": "sev.low"}
UI_FONT, MONO_FONT = "Inter", "JetBrains Mono"
FALLBACK_UI, FALLBACK_MONO = "Segoe UI", "Consolas"

# set by settings ("Reduce motion"): page fades, hover and progress animations off
reduce_motion = False


def css(token: str) -> str:
    return TOKENS[token]


def color(token: str, alpha_pct: float = 100) -> QColor:
    c = QColor(TOKENS[token])
    c.setAlphaF(alpha_pct / 100.0)
    return c


def rgba(token: str, alpha_pct: float) -> str:
    c = QColor(TOKENS[token])
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha_pct / 100:.2f})"


def series(i: int) -> str:
    """The i-th chart-series token, in the palette order (gold is skipped: it is for AI series only)."""
    plain = [t for t in SERIES if t != "series.gold"]
    return plain[i % len(plain)]


def severity_token(severity: str) -> str:
    return SEVERITY.get(str(severity).lower(), "text.secondary")


# ── fonts ─────────────────────────────────────────────────────────────────────
def load_fonts() -> dict:
    """Bundled Inter / JetBrains Mono (SIL OFL); falls back to Segoe UI / Consolas when missing."""
    from PySide6.QtGui import QFontDatabase
    global UI_FONT, MONO_FONT
    got = {}
    for fname, attr, fallback in (("Inter-Variable.ttf", "UI_FONT", FALLBACK_UI),
                                  ("JetBrainsMono-Variable.ttf", "MONO_FONT", FALLBACK_MONO)):
        fid = QFontDatabase.addApplicationFont(str(RESOURCES / "fonts" / fname))
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        globals()[attr] = fams[0] if fams else fallback
        got[attr] = globals()[attr]
    return got


def mono(size: float = 12.5, weight: int = 400):
    from PySide6.QtGui import QFont
    f = QFont(MONO_FONT)
    f.setPointSizeF(size * 0.75)          # px → pt at 96 dpi
    f.setWeight(QFont.Weight(weight))
    f.setStyleHint(QFont.Monospace)
    return f


def ui(size: float = 13, weight: int = 400):
    from PySide6.QtGui import QFont
    f = QFont(UI_FONT)
    f.setPointSizeF(size * 0.75)
    f.setWeight(QFont.Weight(weight))
    return f


# ── icons ─────────────────────────────────────────────────────────────────────
@lru_cache(maxsize=256)
def icon(name: str, token: str = "text.secondary", size: int = 18):
    """A bundled Lucide SVG (ISC licence) recoloured to `token`."""
    from PySide6.QtCore import QByteArray, Qt
    from PySide6.QtGui import QIcon, QPainter, QPixmap
    from PySide6.QtSvg import QSvgRenderer
    path = RESOURCES / "icons" / f"{name}.svg"
    if not path.exists():
        return QIcon()
    svg = path.read_text(encoding="utf-8").replace("currentColor", TOKENS[token])
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    renderer.render(p)
    p.end()
    pm.setDevicePixelRatio(2.0)
    return QIcon(pm)


# ── pyqtgraph ─────────────────────────────────────────────────────────────────
def style_plot(plot) -> None:
    """The card shows through (no separate plot box), muted axes, faint grid, Inter labels (every PlotWidget)."""
    plot.setBackground(None)
    item = plot.getPlotItem()
    for ax in ("left", "bottom", "right", "top"):
        a = item.getAxis(ax)
        a.setTextPen(color("text.muted"))
        a.setPen(color("border.default"))
        a.setStyle(tickFont=ui(11))
    left = item.getAxis("left")
    left.enableAutoSIPrefix(False)
    left.tickStrings = lambda values, scale, spacing, plain=left.tickStrings: (
        [compact(v * scale) for v in values] if values and max(abs(v * scale) for v in values) >= 10_000
        else plain(values, scale, spacing))
    item.showGrid(x=False, y=True, alpha=0.15)


def compact(v: float) -> str:
    """Axis numbers people read: 250M, 1.2B, 45K (not 2.5e+08)."""
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(v) >= size:
            return f"{v / size:.3g}{unit}"
    return f"{v:g}"


def apply_pyqtgraph() -> None:
    import pyqtgraph as pg
    pg.setConfigOptions(antialias=True, background=None, foreground=color("text.muted"))


def apply(app) -> None:
    """Fonts, the stylesheet and chart defaults for the whole application."""
    load_fonts()
    from PySide6.QtGui import QFont
    f = QFont(UI_FONT)
    f.setPointSizeF(13 * 0.75)
    app.setFont(f)
    app.setStyleSheet(qss())
    apply_pyqtgraph()


# ── stylesheet ────────────────────────────────────────────────────────────────
def qss() -> str:
    t = TOKENS
    teal, gold = t["accent.teal"], t["ai.gold"]
    return f"""
/* generated by desktop/theme.py from the colour tokens — do not edit by hand */
QWidget {{ background: {t['bg.app']}; color: {t['text.primary']}; font-family: "{UI_FONT}", "{FALLBACK_UI}";
          font-size: 13px; }}
QToolTip {{ background: {t['bg.raised']}; color: {t['text.primary']}; border: 1px solid {t['border.default']};
           padding: 6px 8px; border-radius: 6px; }}
QMainWindow::separator {{ background: {t['border.subtle']}; }}
QMenuBar {{ background: {t['bg.sidebar']}; color: {t['text.secondary']}; }}
QMenu {{ background: {t['bg.raised']}; border: 1px solid {t['border.default']}; }}
QMenu::item:selected, QMenuBar::item:selected {{ background: {t['bg.selected']}; color: {t['text.primary']}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t['border.default']}; border-radius: 4px; min-height: 24px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {t['border.default']}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}

/* shell */
QFrame#sidebarPane {{ background: {t['bg.sidebar']}; border-right: 1px solid {t['border.subtle']}; }}
QFrame#sidebarPane QWidget {{ background: transparent; }}
QListWidget#sidebar {{ background: transparent; border: none; outline: 0; }}
QLabel#logo {{ font-size: 15px; font-weight: 600; letter-spacing: 2px; color: {t['text.primary']}; padding: 18px 0 10px 18px; }}
QLabel#logoDot {{ color: {gold}; font-size: 16px; padding: 18px 0 10px 0; }}
QFrame#topbar {{ background: {t['bg.sidebar']}; border-bottom: 1px solid {t['border.subtle']}; }}
QFrame#topbar QWidget {{ background: transparent; }}
QLabel#pageTitle {{ font-size: 22px; font-weight: 600; color: {t['text.primary']}; }}
QLabel#breadcrumb {{ color: {t['text.muted']}; font-size: 12px; }}
QLineEdit#masterSearch {{ background: {t['bg.raised']}; border: 1px solid {t['border.default']}; border-radius: 8px;
                          padding: 6px 10px; color: {t['text.primary']}; min-width: 240px; }}
QLineEdit#masterSearch:focus {{ border: 2px solid {teal}; }}
QWidget#paletteOverlay, QWidget#clear, QGraphicsView, QGraphicsView > QWidget {{ background: transparent; border: none; }}
QFrame#palettePanel QLabel {{ background: transparent; }}
QFrame#chartFrame, QFrame#chartFrame QLabel {{ background: transparent; }}
QLabel#richText {{ background: {t['bg.raised']}; border: 1px solid {t['border.default']}; border-radius: 8px;
                   padding: 10px 12px; color: {t['text.primary']}; }}
QFrame#palettePanel {{ background: {t['bg.card']}; border: 1px solid {t['border.default']}; border-radius: 12px; }}
QListWidget#paletteList {{ background: transparent; border: none; outline: 0; }}
QListWidget#paletteList::item {{ color: {t['text.secondary']}; padding-left: 8px; border-left: 2px solid transparent;
                                 border-radius: 0; }}
QListWidget#paletteList::item:hover {{ background: {t['bg.raised']}; }}
QListWidget#paletteList::item:selected {{ background: {t['bg.selected']}; color: {t['text.primary']};
                                          border-left: 2px solid {teal}; }}
QLabel#chip, QPushButton#chip {{ background: {t['bg.card']}; border: 1px solid {t['border.default']};
    border-radius: 12px; padding: 3px 10px; color: {t['text.secondary']}; font-size: 12px; font-weight: 500; }}
QPushButton#chip:hover {{ border-color: {teal}; color: {t['text.primary']}; }}
QLabel#chip[state="ok"], QPushButton#chip[state="ok"] {{ color: {t['mkt.up']}; border-color: {rgba('mkt.up', 40)}; }}
QLabel#chip[state="warn"], QPushButton#chip[state="warn"] {{ color: {t['warn.amber']}; border-color: {rgba('warn.amber', 40)}; }}
QLabel#chip[state="bad"], QPushButton#chip[state="bad"] {{ color: {t['mkt.down']}; border-color: {rgba('mkt.down', 40)}; }}
QLabel#chip[state="teal"] {{ color: {teal}; border-color: {rgba('accent.teal', 50)}; }}
QStatusBar {{ background: {t['bg.sidebar']}; border-top: 1px solid {t['border.subtle']}; min-height: 24px;
             max-height: 24px; color: {t['text.muted']}; font-size: 11px; }}
QStatusBar QLabel {{ color: {t['text.muted']}; font-size: 11px; padding: 0 8px; background: transparent; }}

/* typography */
QLabel#viewTitle {{ font-size: 22px; font-weight: 600; padding: 4px 0 2px 0; }}
QLabel#viewSubtitle {{ color: {t['text.secondary']}; font-size: 13px; }}
QLabel#sectionLabel, QLabel#sectionTitle {{ color: {t['text.muted']}; font-size: 11px; font-weight: 600;
    letter-spacing: 1px; text-transform: uppercase; padding-top: 4px; }}
QLabel#sectionLabel[ai="true"] {{ color: {gold}; }}
QLabel#muted, QLabel#panelHint {{ color: {t['text.muted']}; font-size: 12px; }}
QLabel#detailTitle {{ font-size: 22px; font-weight: 600; }}
QLabel#scores {{ font-family: "{MONO_FONT}", "{FALLBACK_MONO}"; color: {t['text.secondary']}; }}
QLabel#mono {{ font-family: "{MONO_FONT}", "{FALLBACK_MONO}"; }}

/* buttons and inputs */
QPushButton {{ background: {t['bg.raised']}; border: 1px solid {t['border.default']}; padding: 6px 14px;
              border-radius: 8px; color: {t['text.primary']}; }}
QPushButton:hover {{ border-color: {t['accent.teal.hover']}; }}
QPushButton:focus {{ border: 2px solid {teal}; }}
QPushButton:checked {{ background: {t['bg.selected']}; border-color: {teal}; }}
QPushButton:disabled {{ color: {t['text.muted']}; background: {t['bg.card']}; border-color: {t['border.subtle']}; }}
QPushButton#primary {{ background: {teal}; color: {t['text.inverse']}; border: none; font-weight: 600; padding: 8px 18px; }}
QPushButton#primary:hover {{ background: {t['accent.teal.hover']}; }}
QPushButton#primary:pressed {{ background: {t['accent.teal.pressed']}; }}
QPushButton#primary:disabled {{ background: {t['bg.raised']}; color: {t['text.muted']}; }}
QPushButton#verdict {{ font-size: 15px; font-weight: 600; padding: 14px 18px; border-radius: 10px; }}
QPushButton#verdict[kind="confirmed"] {{ border-color: {rgba('sev.critical', 60)}; }}
QPushButton#verdict[kind="false_positive"] {{ border-color: {rgba('mkt.up', 60)}; }}
QPushButton#verdict:hover {{ background: {t['bg.selected']}; }}
QPushButton#link {{ background: transparent; border: none; color: {teal}; padding: 2px 4px; }}
QPushButton#segment {{ border-radius: 0; padding: 5px 12px; }}
QPushButton#segment:checked {{ background: {t['bg.selected']}; color: {teal}; border-color: {teal}; }}
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{ background: {t['bg.raised']}; border: 1px solid {t['border.default']};
    border-radius: 8px; padding: 5px 8px; color: {t['text.primary']}; selection-background-color: {t['bg.selected']}; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QSpinBox:focus {{ border: 2px solid {teal}; }}
QComboBox QAbstractItemView {{ background: {t['bg.raised']}; border: 1px solid {t['border.default']}; }}
QCheckBox {{ background: transparent; }}

/* cards, tables, tabs */
QFrame#card, QFrame#panel {{ background: {t['bg.card']}; border: 1px solid {t['border.default']}; border-radius: 12px; }}
QFrame#card QLabel, QFrame#panel QLabel, QFrame#card QWidget#cardBody {{ background: transparent; }}
QFrame#aiCard {{ background: {rgba('ai.gold', 8)}; border: 1px solid {rgba('ai.gold', 45)}; border-radius: 12px; }}
QFrame#aiCard QLabel {{ background: transparent; }}
QLabel#panelTitle, QLabel#cardTitle {{ font-size: 14px; font-weight: 600; color: {t['text.primary']}; }}
QLabel#aiTitle {{ font-size: 14px; font-weight: 600; color: {gold}; }}
QTableView {{ background: {t['bg.card']}; alternate-background-color: {t['bg.raised']}; border: 1px solid {t['border.default']};
             border-radius: 12px; gridline-color: {t['border.subtle']}; selection-background-color: {t['bg.selected']};
             selection-color: {t['text.primary']}; font-size: 12.5px; }}
QFrame#panel QTableView, QFrame#card QTableView {{ border: none; }}
QHeaderView::section {{ background: {t['bg.card']}; color: {t['text.secondary']}; padding: 8px 6px; border: none;
                       border-bottom: 1px solid {t['border.default']}; font-weight: 600; }}
QTableCornerButton::section {{ background: {t['bg.card']}; border: none; }}
QTabWidget::pane {{ border: 1px solid {t['border.default']}; border-radius: 8px; }}
QTabBar::tab {{ background: transparent; color: {t['text.secondary']}; padding: 8px 14px; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {t['text.primary']}; border-bottom: 2px solid {teal}; }}
QSplitter::handle {{ background: {t['border.subtle']}; }}

/* stat tiles (older screens) */
QFrame#statTile {{ background: {t['bg.card']}; border: 1px solid {t['border.default']}; border-radius: 12px; }}
QFrame#statTile QLabel {{ background: transparent; }}
QFrame#statTile[clickable="true"]:hover {{ background: {t['bg.raised']}; }}
QLabel#tileTitle {{ color: {t['text.muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
QLabel#tileValue {{ font-family: "{MONO_FONT}", "{FALLBACK_MONO}"; font-size: 24px; font-weight: 600; }}
QLabel#tileSub {{ color: {t['text.muted']}; font-size: 12px; }}

/* KPI tiles */
QFrame#kpi {{ background: {t['bg.card']}; border: 1px solid {t['border.default']}; border-radius: 12px; }}
QFrame#kpi:hover {{ background: {t['bg.raised']}; }}
QFrame#kpi[ai="true"] {{ background: {rgba('ai.gold', 8)}; border-color: {rgba('ai.gold', 45)}; }}
QFrame#kpi QLabel, QFrame#kpi QWidget {{ background: transparent; }}
QLabel#kpiLabel {{ color: {t['text.muted']}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
QLabel#kpiValue {{ font-family: "{MONO_FONT}", "{FALLBACK_MONO}"; font-size: 28px; font-weight: 600; color: {t['text.primary']}; }}
QLabel#kpiValue[ai="true"] {{ color: {gold}; }}
QLabel#kpiUnit {{ color: {t['text.muted']}; font-size: 12px; font-weight: 500; }}
QLabel#deltaUp {{ color: {t['mkt.up']}; font-size: 12px; font-weight: 500; }}
QLabel#deltaDown {{ color: {t['mkt.down']}; font-size: 12px; font-weight: 500; }}

/* pills */
QLabel#pill {{ border-radius: 10px; padding: 2px 9px; font-size: 11px; font-weight: 600; background: {t['bg.raised']};
              color: {t['text.secondary']}; border: 1px solid {t['border.default']}; }}
QLabel#pill[sev="critical"] {{ color: {t['sev.critical']}; background: {rgba('sev.critical', 16)}; border: none; }}
QLabel#pill[sev="high"] {{ color: {t['sev.high']}; background: {rgba('sev.high', 16)}; border: none; }}
QLabel#pill[sev="medium"] {{ color: {t['sev.medium']}; background: {rgba('sev.medium', 16)}; border: none; }}
QLabel#pill[sev="low"] {{ color: {t['sev.low']}; background: {rgba('sev.low', 16)}; border: none; }}
QLabel#pill[src="live"] {{ color: {teal}; border: 1px solid {rgba('accent.teal', 50)}; background: transparent; }}
QLabel#pill[src="eod"] {{ color: {t['info.blue']}; border: 1px solid {rgba('info.blue', 50)}; background: transparent; }}
QLabel#pill[src="synthetic"] {{ color: {t['warn.amber']}; border: 1px dashed {t['warn.amber']}; background: transparent; }}
QLabel#pill[ai="true"] {{ color: {gold}; background: {rgba('ai.gold', 14)}; border: 1px solid {rgba('ai.gold', 45)}; }}
QPushButton#aiChip {{ color: {gold}; background: {rgba('ai.gold', 14)}; border: 1px solid {rgba('ai.gold', 45)};
                     border-radius: 10px; padding: 2px 9px; font-size: 11px; }}

/* banners, empty states, toasts */
QFrame#infoBanner {{ background: {rgba('info.blue', 10)}; border: 1px solid {rgba('info.blue', 30)}; border-radius: 8px; }}
QFrame#infoBanner QLabel {{ background: transparent; color: {t['text.secondary']}; font-size: 12.5px; }}
QLabel#banner {{ padding: 8px 12px; border-radius: 8px; background: {rgba('info.blue', 10)};
               border: 1px solid {rgba('info.blue', 30)}; color: {t['text.secondary']}; font-size: 12.5px; }}
QLabel#banner[kind="warn"] {{ background: {rgba('warn.amber', 10)}; border-color: {rgba('warn.amber', 40)}; color: {t['warn.amber']}; }}
QLabel#banner[kind="sample"] {{ background: {rgba('warn.amber', 10)}; border: 1px dashed {t['warn.amber']}; color: {t['warn.amber']};
                               font-weight: 600; }}
QFrame#emptyState {{ background: transparent; }}
QFrame#emptyState QLabel {{ background: transparent; color: {t['text.secondary']}; font-size: 13px; }}
QFrame#toast {{ background: {t['bg.raised']}; border: 1px solid {t['border.default']}; border-radius: 10px; }}
QFrame#toast[ai="true"] {{ border: 1px solid {gold}; }}
QFrame#toast QLabel {{ background: transparent; color: {t['text.primary']}; }}
QFrame#toast[ai="true"] QLabel {{ color: {gold}; }}
QProgressBar {{ background: {t['bg.raised']}; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {teal}; border-radius: 4px; }}
QProgressBar[ai="true"]::chunk {{ background: {gold}; }}
QPlainTextEdit#plain {{ background: {t['bg.card']}; }}
"""
