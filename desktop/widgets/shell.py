"""
App shell (NIRIKSHAK_UI_REDESIGN.md §5): grouped sidebar with Lucide icons and badges (collapsible to a 64 px
icon rail with Ctrl+B), a 56 px top bar (title, breadcrumb, search / command palette, status chips) and the
Ctrl+K command palette.
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate,
    QVBoxLayout, QWidget,
)

from desktop import theme

KEY_ROLE = Qt.UserRole
BADGE_ROLE = Qt.UserRole + 10
CRITICAL_ROLE = Qt.UserRole + 11
HEADER_ROLE = Qt.UserRole + 12
ICON_ROLE = Qt.UserRole + 13
ROW, HEADER = 36, 30
EXPANDED, COLLAPSED = 232, 64


class NavDelegate(QStyledItemDelegate):
    def __init__(self, sidebar: "Sidebar"):
        super().__init__(sidebar)
        self.sidebar = sidebar

    def sizeHint(self, option, index) -> QSize:
        header = index.data(HEADER_ROLE)
        extra = (HEADER if not self.sidebar.collapsed else 12) if header else 0
        return QSize(option.rect.width(), ROW + extra)

    def paint(self, p: QPainter, option, index) -> None:
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect)
        header = index.data(HEADER_ROLE)
        collapsed = self.sidebar.collapsed
        if header:
            hh = HEADER if not collapsed else 12
            if not collapsed:
                p.setFont(theme.ui(11, 600))
                p.setPen(theme.color("ai.gold" if header == "AI" else "text.muted"))
                p.drawText(QRectF(r.x() + 18, r.y() + 8, r.width() - 24, hh - 8), Qt.AlignLeft | Qt.AlignVCenter,
                           header)
            else:
                p.setPen(theme.color("border.default"))
                p.drawLine(int(r.x() + 16), int(r.y() + 6), int(r.right() - 16), int(r.y() + 6))
            r.setTop(r.top() + hh)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        item = QRectF(r.x() + 8, r.y() + 2, r.width() - 16, r.height() - 4)
        if selected:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("bg.selected"))
            p.drawRoundedRect(item, 8, 8)
            p.setBrush(theme.color("accent.teal"))
            p.drawRoundedRect(QRectF(item.x(), item.y() + 6, 3, item.height() - 12), 1.5, 1.5)
        elif hover:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("bg.raised"))
            p.drawRoundedRect(item, 8, 8)
        ic = theme.icon(index.data(ICON_ROLE) or "circle", "accent.teal" if selected else "text.secondary", 18)
        ix = item.x() + (item.width() - 18) / 2 if collapsed else item.x() + 12
        ic.paint(p, int(ix), int(item.center().y() - 9), 18, 18)
        badge = index.data(BADGE_ROLE)
        critical = bool(index.data(CRITICAL_ROLE))
        if not collapsed:
            p.setFont(theme.ui(13, 600 if selected else 400))
            p.setPen(theme.color("text.primary" if selected else "text.secondary"))
            p.drawText(QRectF(item.x() + 40, item.y(), item.width() - 90, item.height()), Qt.AlignLeft | Qt.AlignVCenter,
                       index.data(Qt.DisplayRole))
            if badge:
                p.setFont(theme.mono(11, 600))
                text = str(badge)
                w = max(22, p.fontMetrics().horizontalAdvance(text) + 14)
                pill = QRectF(item.right() - w - 8, item.center().y() - 9, w, 18)
                tok = "sev.critical" if critical else "accent.teal"
                p.setPen(theme.color(tok))
                p.setBrush(theme.color(tok, 16 if critical else 0))
                p.drawRoundedRect(pill, 9, 9)
                p.drawText(pill, Qt.AlignCenter, text)
        elif badge:
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color("sev.critical" if critical else "accent.teal"))
            p.drawEllipse(QRectF(item.center().x() + 6, item.y() + 4, 7, 7))
        p.restore()


class Sidebar(QFrame):
    """The navigation pane. `self.nav` is the QListWidget (one item per screen, text = screen title)."""

    def __init__(self, views, groups, icons, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebarPane")
        self.collapsed = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 8)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.logo = QLabel("NIRIKSHAK")
        self.logo.setObjectName("logo")
        self.dot = QLabel("●")
        self.dot.setObjectName("logoDot")
        self.dot.setToolTip("Nirikshak AI — gold marks everything the AI learned")
        head.addWidget(self.logo)
        head.addWidget(self.dot)
        head.addStretch(1)
        lay.addLayout(head)
        self.nav = QListWidget()
        self.nav.setObjectName("sidebar")
        self.nav.setItemDelegate(NavDelegate(self))
        self.nav.setMouseTracking(True)
        self.nav.setVerticalScrollMode(QListWidget.ScrollPerPixel)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        first = {ks[0]: g for g, ks in groups}
        for key, title, description in views:
            it = QListWidgetItem(title)
            it.setData(KEY_ROLE, key)
            it.setData(ICON_ROLE, icons.get(key))
            it.setData(HEADER_ROLE, first.get(key))
            it.setToolTip(f"{title} — {description}")
            self.nav.addItem(it)
        lay.addWidget(self.nav, 1)
        self.setFixedWidth(EXPANDED)

    def toggle(self) -> None:
        self.set_collapsed(not self.collapsed)

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = collapsed
        self.setFixedWidth(COLLAPSED if collapsed else EXPANDED)
        self.logo.setText("N" if collapsed else "NIRIKSHAK")
        self.nav.doItemsLayout()
        self.nav.viewport().update()

    def set_badge(self, key: str, count: Optional[int], critical: bool = False) -> None:
        for i in range(self.nav.count()):
            it = self.nav.item(i)
            if it.data(KEY_ROLE) == key:
                it.setData(BADGE_ROLE, count or None)
                it.setData(CRITICAL_ROLE, bool(critical))
                return


class TopBar(QFrame):
    """56 px: page title + breadcrumb · search (Ctrl+K: command palette) · status chips."""

    def __init__(self, search: QLineEdit, chips, parent=None):
        super().__init__(parent)
        self.setObjectName("topbar")
        self.setFixedHeight(56)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 0, 16, 0)
        lay.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(0)
        self.title = QLabel("")
        self.title.setObjectName("pageTitle")
        self.crumb = QLabel("")
        self.crumb.setObjectName("breadcrumb")
        left.addStretch(1)
        left.addWidget(self.title)
        left.addWidget(self.crumb)
        left.addStretch(1)
        lay.addLayout(left)
        lay.addStretch(1)
        lay.addWidget(search, 0, Qt.AlignVCenter)
        lay.addStretch(1)
        for c in chips:
            c.setObjectName("chip")
            lay.addWidget(c, 0, Qt.AlignVCenter)

    def set_page(self, title: str, crumb: str = "") -> None:
        self.title.setText(title)
        self.crumb.setText(crumb)
        self.crumb.setVisible(bool(crumb))


class CommandPalette(QDialog):
    """Ctrl+K: jump to any screen, run an action, or search a symbol / alert (Enter on free text)."""

    def __init__(self, commands: list, on_search: Callable[[str], None], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Command palette")
        self.setObjectName("palette")
        self.setModal(True)
        self.resize(560, 420)
        self.commands, self.on_search = commands, on_search
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        self.input = QLineEdit()
        self.input.setObjectName("masterSearch")
        self.input.setPlaceholderText("Jump to a screen, run an action, or type a symbol / alert…")
        self.list = QListWidget()
        lay.addWidget(self.input)
        lay.addWidget(self.list, 1)
        hint = QLabel("↑↓ to choose · Enter to run · Esc to close")
        hint.setObjectName("muted")
        lay.addWidget(hint)
        self.input.textChanged.connect(self._filter)
        self.input.returnPressed.connect(self._run)
        self.list.itemActivated.connect(lambda _: self._run())
        self._filter("")

    def _filter(self, text: str) -> None:
        q = text.strip().lower()
        self.list.clear()
        for label, kind, fn in self.commands:
            if not q or q in label.lower():
                it = QListWidgetItem(f"{label}    ·  {kind}")
                it.setData(Qt.UserRole, fn)
                self.list.addItem(it)
        if q:
            it = QListWidgetItem(f"Search “{text.strip()}” in instruments and alerts    ·  search")
            it.setData(Qt.UserRole, lambda t=text.strip(): self.on_search(t))
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)

    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Down, Qt.Key_Up) and self.list.count():
            row = self.list.currentRow() + (1 if e.key() == Qt.Key_Down else -1)
            self.list.setCurrentRow(max(0, min(self.list.count() - 1, row)))
            return
        super().keyPressEvent(e)

    def _run(self) -> None:
        it = self.list.currentItem()
        if it is None:
            return
        fn = it.data(Qt.UserRole)
        self.accept()
        fn()

