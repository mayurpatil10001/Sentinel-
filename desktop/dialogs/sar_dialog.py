"""
Draft SAR viewer/exporter. This is the ONLY place PFUTP regulation text is
shown (it is part of the SAR export, labelled informational and unverified by
app/alerts/sebi_report.py). Nothing is ever filed: the analyst saves the
draft and submits it themselves.
"""
from pathlib import Path

from PySide6.QtGui import QFont, QGuiApplication, QPageSize, QPdfWriter, QTextDocument
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from desktop.widgets.common import Banner


def save_sar_txt(text: str, path: str) -> None:
    Path(path).write_text(text, encoding="utf-8")


def save_sar_pdf(text: str, path: str) -> None:
    writer = QPdfWriter(path)
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setTitle("NIRIKSHAK draft SAR")
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Consolas", 8))
    doc.setPlainText(text)
    doc.print_(writer)


class SarDialog(QDialog):
    def __init__(self, sar: dict, parent=None):
        super().__init__(parent)
        self.sar = sar
        self.text = sar.get("text_document") or ""
        self.setWindowTitle(f"Draft SAR — {sar.get('case_reference', '')}")
        self.resize(820, 720)

        banner = Banner(
            "DRAFT — not filed. Review every fact before any submission; NIRIKSHAK never "
            "files anything with SEBI. Regulation references in this draft are informational "
            "and unverified.", kind="warn",
        )
        self.body = QPlainTextEdit(self.text)
        self.body.setReadOnly(True)
        self.body.setFont(QFont("Consolas", 9))

        copy_btn = QPushButton("Copy text")
        copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text))
        txt_btn = QPushButton("Save as .txt…")
        txt_btn.clicked.connect(lambda: self._save("Text (*.txt)", ".txt", save_sar_txt))
        pdf_btn = QPushButton("Save as .pdf…")
        pdf_btn.clicked.connect(lambda: self._save("PDF (*.pdf)", ".pdf", save_sar_pdf))
        self.saved_label = QLabel("")

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        for b in (copy_btn, txt_btn, pdf_btn):
            buttons.addButton(b, QDialogButtonBox.ActionRole)

        layout = QVBoxLayout(self)
        layout.addWidget(banner)
        layout.addWidget(self.body, 1)
        layout.addWidget(self.saved_label)
        layout.addWidget(buttons)

    def _save(self, filter_: str, suffix: str, writer) -> None:
        default = f"SAR_DRAFT_{self.sar.get('case_reference', 'alert')}{suffix}"
        path, _ = QFileDialog.getSaveFileName(self, "Save draft SAR", default, filter_)
        if path:
            writer(self.text, path)
            self.saved_label.setText(f"Saved: {path}")
