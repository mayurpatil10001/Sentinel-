"""Settings dialog. Never shows or stores the Fyers secret (read from .env only)."""
from dataclasses import replace

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QWidget,
)

from app.services import presentation_service
from desktop.settings import Settings


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self._settings = settings

        self.db_path = QLineEdit(settings.db_path)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        db_row = QWidget()
        h = QHBoxLayout(db_row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.db_path)
        h.addWidget(browse)

        self.interval = QSpinBox()
        self.interval.setRange(1, 60)
        self.interval.setSuffix(" min")
        self.interval.setValue(settings.scan_interval_minutes)

        self.mode = QComboBox()
        self.mode.addItems(["live", "demo"])
        self.mode.setCurrentText(settings.mode)

        self.provider = QComboBox()
        self.provider.addItem("Fyers (needs the daily Fyers login)", "fyers")
        self.provider.addItem("Upstox (Analytics Token from .env, no daily login)", "upstox")
        self.provider.setCurrentIndex(max(0, self.provider.findData(settings.data_provider)))
        self.app_id = QLineEdit(settings.fyers_app_id)
        self.redirect = QLineEdit(settings.fyers_redirect_uri)
        self.autostart = QCheckBox("Start the scheduler when the app opens (live mode)")
        self.autostart.setChecked(settings.auto_start_scheduler)
        self.windows = QCheckBox("Open the app when I sign in to Windows")
        self.windows.setChecked(settings.start_with_windows)
        self.sound = QCheckBox("Play a sound when a scan creates a new high or critical alert")
        self.sound.setChecked(settings.alert_sound)
        from desktop.settings import default_market_dir
        self.market = QLineEdit(settings.market_data_dir)
        self.market.setPlaceholderText(f"default: {default_market_dir(settings)}")
        market_browse = QPushButton("Browse…")
        market_browse.clicked.connect(self._browse_market)
        market_row = QWidget()
        mh = QHBoxLayout(market_row)
        mh.setContentsMargins(0, 0, 0, 0)
        mh.addWidget(self.market)
        mh.addWidget(market_browse)
        self.motion = QCheckBox("Reduce motion (no page fades or animations)")
        self.motion.setChecked(settings.reduce_motion)
        self.target = QSpinBox()
        self.target.setRange(1, 500)
        self.target.setValue(settings.review_target)
        self.target.setSuffix(" reviews / day")
        self.reviewer = QLineEdit(settings.reviewer_name)
        if presentation_service.active:
            self.reviewer.setEchoMode(QLineEdit.Password)
        self.reviewer.setPlaceholderText("your name, recorded on each verdict")

        form = QFormLayout(self)
        form.addRow("Database file", db_row)
        form.addRow("Scan interval", self.interval)
        form.addRow("Mode", self.mode)
        form.addRow("Market data from", self.provider)
        form.addRow("Fyers app ID", self.app_id)
        form.addRow("Fyers redirect URI", self.redirect)
        form.addRow("Auto-start scheduler", self.autostart)
        form.addRow("Start with Windows", self.windows)
        form.addRow("Alert sound", self.sound)
        form.addRow("Reviewer name", self.reviewer)
        form.addRow("Daily review target", self.target)
        form.addRow("Motion", self.motion)
        form.addRow("Market data folder", market_row)
        note = QLabel(
            "The Fyers secret and the Upstox token are read from .env only. They are never shown or saved here.\n"
            "The provider not chosen is used only when the chosen one fails; a change applies at once.\n"
            "Database file, mode and market data folder take effect after restarting the app."
        )
        note.setWordWrap(True)
        form.addRow(note)

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _browse_market(self):
        path = QFileDialog.getExistingDirectory(self, "Market data folder", self.market.text())
        if path:
            self.market.setText(path)

    def _browse(self):
        path, _ = QFileDialog.getSaveFileName(self, "Database file", self.db_path.text(), "SQLite (*.db)")
        if path:
            self.db_path.setText(path)

    def result_settings(self) -> Settings:
        return replace(
            self._settings,
            db_path=self.db_path.text().strip() or self._settings.db_path,
            scan_interval_minutes=self.interval.value(),
            mode=self.mode.currentText(),
            data_provider=self.provider.currentData(),
            fyers_app_id=self.app_id.text().strip(),
            fyers_redirect_uri=self.redirect.text().strip(),
            reviewer_name=self.reviewer.text().strip(),
            reduce_motion=self.motion.isChecked(),
            review_target=self.target.value(),
            market_data_dir=self.market.text().strip(),
            auto_start_scheduler=self.autostart.isChecked(),
            start_with_windows=self.windows.isChecked(),
            alert_sound=self.sound.isChecked(),
        )
