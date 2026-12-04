"""
CSV export of any table, exactly as shown (current filter and sort order).

Values are written raw (numbers unformatted, dates ISO) so the CSV is usable
for analysis. Rows that carry `is_sample_data` get a "Sample data" column so
synthetic rows stay labelled outside the app. Text that a spreadsheet would
run as a formula (starting with = + - @, tab or CR) is prefixed with a quote.
"""
import csv
from typing import Any

FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = "; ".join(str(v) for v in value)
    if isinstance(value, str) and value.startswith(FORMULA_START):
        return "'" + value
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def table_rows(table_view) -> tuple[list[str], list[list[Any]]]:
    """Header + visible rows (proxy order) of a make_table() view."""
    proxy = table_view.model()
    source = proxy.sourceModel()
    rows = [proxy.source_row(r) for r in range(proxy.rowCount())]
    keys = [c[0] for c in source.columns]
    headers = [c[1] for c in source.columns]
    sample = any("is_sample_data" in r for r in rows)
    if sample:
        headers.append("Sample data")
    out = []
    for r in rows:
        line = [_cell(r.get(k)) for k in keys]
        if sample:
            line.append("yes" if r.get("is_sample_data") else "no")
        out.append(line)
    return headers, out


def write_csv(db, headers: list, rows: list, path: str, what: str, who: str = "", real_names: bool = False) -> int:
    """Write rows to `path` (UTF-8 with BOM so Excel reads ₹ etc.), names as tokens unless `real_names`. Returns row count."""
    from app.services import presentation_service as ps
    if real_names:
        ps.record_reveal(db, what, who, len(rows))
    else:
        rows = ps.masker(db)(rows)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)
    return len(rows)
