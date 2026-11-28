"""
Fyers daily login. Opens the Fyers login page in the user's SYSTEM browser
(the only browser use in the app) and takes the pasted redirect URL or
auth_code. The secret stays in .env; the token is stored by fyers_auth on disk.
"""
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)


class FyersLoginDialog(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent or ctx)
        self.ctx = ctx
        self.setWindowTitle("Login to Fyers")
        self.setMinimumWidth(560)

        steps = QLabel(
            "Fyers access tokens expire every day.\n"
            "1. Open the Fyers login page in your browser and sign in.\n"
            "2. Paste the full redirect URL (or just the auth_code) below and activate."
        )
        steps.setWordWrap(True)

        self.open_button = QPushButton("1. Open Fyers login in browser")
        self.open_button.clicked.connect(self.open_login)

        self.code = QLineEdit()
        self.code.setPlaceholderText("2. Paste the redirect URL or auth_code here")
        self.code.returnPressed.connect(self.activate)
        self.activate_button = QPushButton("Activate session")
        self.activate_button.clicked.connect(self.activate)
        row = QHBoxLayout()
        row.addWidget(self.code, 1)
        row.addWidget(self.activate_button)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.setObjectName("dialogMessage")

        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(steps)
        layout.addWidget(self.open_button)
        layout.addLayout(row)
        layout.addWidget(self.message)
        layout.addWidget(buttons)

    def open_login(self):
        from app.services import live_service

        def opened(result):
            url = QUrl(result["auth_url"])
            if url.scheme() != "https":
                self.message.setText("Refusing to open a non-https login URL.")
                return
            QDesktopServices.openUrl(url)
            self.message.setText("Login page opened in your browser. After signing in, paste the redirect URL above.")

        self.ctx.run_task(live_service.generate_auth_url, opened)

    def activate(self):
        from app.services import live_service

        text = self.code.text().strip()
        if not text:
            self.message.setText("Paste the redirect URL or auth_code first.")
            return
        self.activate_button.setEnabled(False)
        self.message.setText("Activating…")

        def done(result):
            self.activate_button.setEnabled(True)
            self.code.clear()
            self.message.setText(result.get("message", "Fyers session active."))
            self.ctx.refresh_status()
            self.accept()

        def failed(message, _tb):
            self.activate_button.setEnabled(True)
            self.message.setText(f"Activation failed: {message}")

        from desktop.workers import run_async
        run_async(lambda: live_service.exchange_token(text), on_result=done, on_error=failed, owner=self)
