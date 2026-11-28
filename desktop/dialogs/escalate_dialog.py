"""Confirmation dialog for recording an escalation to SEBI (with notes)."""
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout


class EscalateDialog(QDialog):
    def __init__(self, alert: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mark escalated to SEBI")
        text = QLabel(
            f"Mark {alert['instrument_symbol']} — {alert['pattern_type'].replace('_', ' ')} "
            "as ESCALATED to SEBI?\n\n"
            "This changes the alert's status and adds an escalation note to its record. "
            "NIRIKSHAK does not send or file anything; submit the SAR through SEBI's own "
            "channels after reviewing it."
        )
        text.setWordWrap(True)
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setPlaceholderText("Notes (e.g. reference of your submission, who reviewed it)")
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Mark escalated")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(text)
        layout.addWidget(self.notes_edit)
        layout.addWidget(buttons)

    def notes(self) -> str:
        return self.notes_edit.toPlainText().strip()
