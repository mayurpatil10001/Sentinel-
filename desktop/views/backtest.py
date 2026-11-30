"""
Backtest: results from backtest/results/*.json and backtest/REPORT.md, with
the "untestable" verdicts shown prominently.

Dropped from the HTML: "Methodology Standard 100% Honest / Zero False Claims"
tile, and the PFUTP regulation clause line in the references (clause text
appears only in SAR exports).
"""
import json

from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSplitter,
    QVBoxLayout, QWidget,
)

from app.services import backtest_service
from desktop import theme
from desktop.views.base import BaseView
from desktop.widgets.common import Banner, StatTile, make_table

CASE_COLUMNS = [
    ("case_id", "Case", "text"),
    ("run_verdict", "Verdict", "text"),
    ("testability_verdict_pre_run", "Pre-run testability", "text"),
    ("order_reference", "SEBI order", "text"),
    ("order_date", "Order date", "text"),
    ("alleged_pattern", "Alleged pattern", "text"),
]
NC_COLUMNS = [
    ("symbol", "Symbol", "text"),
    ("dates_tested", "Days tested", "int"),
    ("dates_flagged", "Days flagged", "int"),
    ("fp_rate", "Flag rate", "float3"),
    ("data_quality_note", "Data quality", "text"),
]
# Copied verbatim from the HTML dashboard (citations not re-verified here).
REFERENCES = (
    "• Aggarwal & Wu (2006): Stock Market Manipulations — Theory and Evidence. Journal of Finance.\n"
    "• Comerton-Forde & Putniņš (2015): Economics of Stock Market Manipulation. "
    "Journal of Financial Markets.\n"
    "• Ni, Pearson & Poteshman (2005): Stock Price Clustering on Option Expiration Dates. "
    "Journal of Financial Economics."
)


class BacktestView(BaseView):
    key = "backtest"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("Backtest")
        title.setObjectName("viewTitle")
        reload_btn = QPushButton("↻ Reload results")
        reload_btn.clicked.connect(self.refresh)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(reload_btn)

        self.honest = Banner("", kind="warn")
        self.t_cases, self.t_untestable, self.t_testable, self.t_nc = (
            StatTile("SEBI cases catalogued"), StatTile("Untestable"),
            StatTile("Testable / partially testable"), StatTile("Negative-control days"))
        tiles = QGridLayout()
        for i, t in enumerate((self.t_cases, self.t_untestable, self.t_testable, self.t_nc)):
            tiles.addWidget(t, 0, i)

        self.cases, self.cases_model, _ = make_table(CASE_COLUMNS)
        self.cases.selectionModel().selectionChanged.connect(self._case_selected)
        self.case_detail = QPlainTextEdit()
        self.case_detail.setReadOnly(True)
        split = QSplitter()
        split.addWidget(self.cases)
        split.addWidget(self.case_detail)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)

        self.nc, self.nc_model, _ = make_table(NC_COLUMNS)
        self.section = QComboBox()
        self.section.currentTextChanged.connect(self._show_section)
        self.section_text = QPlainTextEdit()
        self.section_text.setReadOnly(True)
        report = QWidget()
        r = QVBoxLayout(report)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(self.section)
        r.addWidget(self.section_text, 1)
        lower = QSplitter()
        lower.addWidget(self.nc)
        lower.addWidget(report)

        refs = QLabel("Academic references\n" + REFERENCES)
        refs.setWordWrap(True)

        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addWidget(self.honest)
        layout.addLayout(tiles)
        layout.addWidget(QLabel("SEBI cases (select one for the full finding)"))
        layout.addWidget(split, 2)
        nc_title = QLabel("Negative controls (liquid large-caps, price/volume adapter)  ·  REPORT.md")
        nc_title.setWordWrap(True)
        layout.addWidget(nc_title)
        layout.addWidget(lower, 2)
        layout.addWidget(refs)
        self.tables = [("SEBI cases", self.cases), ("Negative controls", self.nc)]
        self._sections = {}

    def refresh(self) -> None:
        self.run(backtest_service.get_results, self._loaded)

    def _loaded(self, data: dict) -> None:
        s = data["summary"]
        self.honest.setText(s.get("honest_note", ""))
        self.t_cases.set(s["total_cases"], "from backtest/results/*_result.json")
        self.t_untestable.set(s["untestable"], "structurally untestable with public data",
                              "warn.amber" if s["untestable"] else None)
        self.t_testable.set(f"{s['testable']} / {s['partially_testable']}", "")
        nc_days, nc_rate = s.get("negative_control_days"), s.get("negative_control_fp_rate")
        self.t_nc.set(nc_days if nc_days is not None else "—",
                      "not run" if nc_days is None else
                      f"flag rate {nc_rate:.1%} on non-manipulated days (price/volume adapter only; "
                      "not a validated false-positive rate)")

        self.cases_model.set_rows(data["cases"])
        if data["cases"]:
            self.cases.selectRow(0)
        per_symbol = ((data.get("negative_controls") or {}).get("summary") or {}).get("per_symbol") or {}
        self.nc_model.set_rows([{"symbol": k, **v} for k, v in per_symbol.items()])

        self._sections = data.get("report_sections") or {}
        self.section.blockSignals(True)
        self.section.clear()
        self.section.addItems(list(self._sections))
        self.section.blockSignals(False)
        if self._sections:
            # first section with a body (the report title section is empty)
            first = next((k for k, v in self._sections.items() if v.strip()), self.section.itemText(0))
            self.section.setCurrentText(first)
            self._show_section(first)

    def _show_section(self, name: str) -> None:
        self.section_text.setPlainText(self._sections.get(name, ""))

    def _case_selected(self, *_) -> None:
        rows = self.cases.selectionModel().selectedRows()
        if not rows:
            return
        c = self.cases_model.row(self.cases.model().mapToSource(rows[0]).row())
        parts = [
            f"{c.get('case_id')} — {c.get('run_verdict')}",
            "",
            "Conclusion:", c.get("overall_conclusion") or "—",
        ]
        if c.get("what_was_wrong_previously"):
            parts += ["", "What was wrong previously:", c["what_was_wrong_previously"]]
        if c.get("inapplicable_detectors"):
            parts += ["", "Detectors that cannot apply:", json.dumps(c["inapplicable_detectors"], indent=2)]
        if c.get("_integrity_note"):
            parts += ["", "Integrity note:", c["_integrity_note"]]
        parts += ["", f"Log: {c.get('log_file') or '—'}   ·   file: {c.get('_source_file')}"]
        self.case_detail.setPlainText("\n".join(str(p) for p in parts))
