"""
Generic read-only table model over a list of dicts (rows from the service
layer — never ORM objects), with sortable columns.

A column is (key, header, kind) where kind is one of:
  "text" | "int" | "float3" | "money" | "severity" | "datetime"
Numeric kinds sort numerically and render in a monospace font.
"""
from typing import Any, Callable, Optional, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from desktop import theme

NUMERIC = {"int", "float3", "money", "pct", "z", "share", "timeline"}
SORT_ROLE = Qt.UserRole + 1
RAW_ROLE = Qt.UserRole + 2          # the unformatted value (the table delegate draws score bars from it)
MARK_ROLE = Qt.UserRole + 3         # decoration text (e.g. "SAMPLE DATA"); the delegate draws it as a dashed marker
FLASH_ROLE = Qt.UserRole + 4        # row["_flash_<key>"] = "up" / "down": the delegate tints the cell briefly


def format_value(value: Any, kind: str) -> str:
    if value is None or value == "":
        return "—"
    if kind == "int":
        return f"{int(value):,}"
    if kind == "float3":
        return f"{float(value):.3f}"
    if kind == "money":
        return f"₹{float(value):,.0f}"
    if kind == "severity":
        return str(value).upper()
    if kind == "pct":
        return f"{float(value):+.2f}%"
    if kind == "z":
        return f"{float(value):+.2f}"
    if kind == "share":
        return f"{float(value) * 100:.0f}%"
    if kind == "spark":
        return ""
    if kind == "timeline":
        return f"v{int(value)}"
    if kind == "datetime":
        return str(value).replace("T", " ")[:19]
    return str(value)


class DictTableModel(QAbstractTableModel):
    def __init__(self, columns: Sequence[tuple], parent=None,
                 decorate: Optional[Callable[[dict, str], Optional[str]]] = None):
        super().__init__(parent)
        self.columns = list(columns)
        self.rows: list[dict] = []
        # decorate(row, key) -> extra text appended to a cell (e.g. "SAMPLE DATA")
        self._decorate = decorate

    def set_rows(self, rows: Sequence[dict]) -> None:
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def row(self, index: int) -> dict:
        return self.rows[index]

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.columns)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.columns[section][1]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        key, _header, kind = self.columns[index.column()]
        value = row.get(key)
        if role == Qt.DisplayRole:
            text = format_value(value, kind)
            return text
        if role == SORT_ROLE:
            if kind in NUMERIC:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return float("-inf")
            return "" if value is None else str(value).lower()
        if role == RAW_ROLE:
            return value
        if role == FLASH_ROLE:
            return row.get(f"_flash_{key}")
        if role == MARK_ROLE:
            return self._decorate(row, key) if self._decorate else None
        if role == Qt.ToolTipRole:
            mark = self._decorate(row, key) if self._decorate else None
            tip = row.get(f"_tip_{key}")
            text = format_value(value, kind)
            parts = [p for p in (tip, f"{text} — {mark}" if mark else None) if p]
            if parts:
                return "\n".join(parts)
            return text if len(text) > 28 else None     # elided cells show their full text
        if role == Qt.FontRole and kind in NUMERIC:
            return theme.mono(12.5)
        if role == Qt.TextAlignmentRole and kind in NUMERIC:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and kind == "severity":
            return theme.color(theme.severity_token(str(value))) if value else None
        return None


class FilterProxy(QSortFilterProxyModel):
    """Sorts by SORT_ROLE; filters rows with a predicate over the row dict."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)
        self._predicate: Callable[[dict], bool] = lambda row: True

    def set_predicate(self, predicate: Callable[[dict], bool]) -> None:
        if hasattr(self, "beginFilterChange"):  # Qt >= 6.10; invalidateFilter() is deprecated there
            self.beginFilterChange()
            self._predicate = predicate
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self._predicate = predicate
            self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent):
        return self._predicate(self.sourceModel().row(source_row))

    def source_row(self, proxy_row: int) -> dict:
        return self.sourceModel().row(self.mapToSource(self.index(proxy_row, 0)).row())
