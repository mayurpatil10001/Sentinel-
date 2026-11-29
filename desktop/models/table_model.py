"""
Generic read-only table model over a list of dicts (rows from the service
layer — never ORM objects), with sortable columns.

A column is (key, header, kind) where kind is one of:
  "text" | "int" | "float3" | "money" | "severity" | "datetime"
Numeric kinds sort numerically and render in a monospace font.
"""
from typing import Any, Callable, Optional, Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor, QFont

SEVERITY_COLORS = {
    "critical": "#f85149",
    "high": "#ff7b72",
    "medium": "#e3b341",
    "low": "#3fb950",
}
NUMERIC = {"int", "float3", "money"}
SORT_ROLE = Qt.UserRole + 1
_MONO = QFont("Consolas")
_MONO.setStyleHint(QFont.Monospace)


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
            extra = self._decorate(row, key) if self._decorate else None
            return f"{text}  [{extra}]" if extra else text
        if role == SORT_ROLE:
            if kind in NUMERIC:
                try:
                    return float(value)
                except (TypeError, ValueError):
                    return float("-inf")
            return "" if value is None else str(value).lower()
        if role == Qt.ToolTipRole:
            return row.get(f"_tip_{key}")
        if role == Qt.FontRole and kind in NUMERIC:
            return _MONO
        if role == Qt.TextAlignmentRole and kind in NUMERIC:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ForegroundRole and kind == "severity":
            color = SEVERITY_COLORS.get(str(value).lower())
            return QColor(color) if color else None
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
