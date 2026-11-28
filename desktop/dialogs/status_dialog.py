"""
Status-change dialog: every lifecycle change asks for a reason (at least
MIN_REASON_CHARS characters); closing also asks for the outcome, which is
stored on the status event and becomes a Phase 3 verdict.
"""
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QPlainTextEdit, QVBoxLayout,
)

from app.alerts.manager import CLOSE_OUTCOMES, MIN_REASON_CHARS

TITLES = {
    "investigating": "Mark under investigation",
    "escalated": "Mark escalated to SEBI",
    "closed": "Close alert",
    "open": "Reopen alert",
}
EXPLAIN = {
    "escalated": ("This records that you escalated the alert to SEBI. NIRIKSHAK does not send or file "
                  "anything; submit the SAR through SEBI's own channels after reviewing it."),
    "closed": ("Choose the outcome of your review. It is stored with this status change and will be "
               "used as a training label (verdict) for the AI in a later phase."),
    "open": "Reopening puts the alert back in the open queue.",
    "investigating": "The alert moves to your investigation queue.",
}
OUTCOME_LABELS = {
    "confirmed_manipulation": "Confirmed manipulation",
    "false_positive": "False positive",
    "inconclusive": "Inconclusive",
}


class StatusDialog(QDialog):
    def __init__(self, alert: dict, new_status: str, parent=None):
        super().__init__(parent)
        self.new_status = new_status
        self.setWindowTitle(TITLES.get(new_status, new_status))
        self.setMinimumWidth(480)
        head = QLabel(
            f"{alert['instrument_symbol']} — {alert['pattern_type'].replace('_', ' ')}: "
            f"{alert.get('status', 'open')} → {new_status}\n\n{EXPLAIN.get(new_status, '')}"
        )
        head.setWordWrap(True)

        self.reason_edit = QPlainTextEdit()
        self.reason_edit.setPlaceholderText(f"Reason (required, at least {MIN_REASON_CHARS} characters)")
        self.reason_edit.textChanged.connect(self._validate)
        self.counter = QLabel("")
        self.outcome_box = QComboBox()
        self.outcome_box.addItem("Choose an outcome…", None)
        for key in CLOSE_OUTCOMES:
            self.outcome_box.addItem(OUTCOME_LABELS[key], key)
        self.outcome_box.currentIndexChanged.connect(self._validate)

        form = QFormLayout()
        if new_status == "closed":
            form.addRow("Outcome", self.outcome_box)
        form.addRow("Reason", self.reason_edit)
        form.addRow("", self.counter)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText(TITLES.get(new_status, "Apply"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(head)
        layout.addLayout(form)
        layout.addWidget(self.buttons)
        self._validate()

    def reason(self) -> str:
        return self.reason_edit.toPlainText().strip()

    def outcome(self):
        return self.outcome_box.currentData() if self.new_status == "closed" else None

    def is_valid(self) -> bool:
        return len(self.reason()) >= MIN_REASON_CHARS and (
            self.new_status != "closed" or self.outcome() is not None)

    def _validate(self) -> None:
        n = len(self.reason())
        self.counter.setText(f"{n} / {MIN_REASON_CHARS} characters minimum")
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(self.is_valid())
