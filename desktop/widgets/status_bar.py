"""Main-window status bar: mode, Fyers, last scan, scheduler + Start/Stop, DB path."""
from PySide6.QtWidgets import QLabel, QPushButton, QStatusBar


class AppStatusBar(QStatusBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode_label = QLabel()
        self.mode_label.setObjectName("modeBadge")
        self.fyers_label = QLabel("Fyers: …")
        self.fyers_button = QPushButton("Login to Fyers…")
        self.scan_label = QLabel("Last scan: …")
        self.scheduler_label = QLabel("Scheduler …")
        self.scheduler_button = QPushButton("Start scheduler")
        self.scheduler_button.setObjectName("schedulerToggle")
        self.scheduler_button.setCheckable(True)
        self.scheduler_button.setToolTip(
            "Scheduled scans only run while this is on. Off by default; "
            "change 'Auto-start scheduler' in Settings."
        )
        self.db_label = QLabel()
        self.db_label.setObjectName("dbPath")

        for w in (self.mode_label, self.fyers_label, self.fyers_button, self.scan_label,
                  self.scheduler_label, self.scheduler_button):
            self.addWidget(w)
        self.addPermanentWidget(self.db_label)

    def set_mode(self, mode: str) -> None:
        live = mode == "live"
        self.mode_label.setText("LIVE" if live else "DEMO")
        self.mode_label.setProperty("mode", "live" if live else "demo")
        self.mode_label.setToolTip(
            "LIVE: real Fyers data only." if live
            else "DEMO: synthetic sample data. Nothing here is a real detection."
        )
        self.mode_label.style().unpolish(self.mode_label)
        self.mode_label.style().polish(self.mode_label)

    def update_status(self, st: dict) -> None:
        self.set_mode(st.get("mode", "live"))

        fy = st.get("fyers") or {}
        self.fyers_button.setText("Re-authenticate…" if fy.get("token_valid") else "Login to Fyers…")
        if fy.get("token_valid"):
            self.fyers_label.setText(f"Fyers: connected ({fy.get('token_date') or 'today'})")
        elif fy.get("error"):
            self.fyers_label.setText("Fyers: unavailable")
            self.fyers_label.setToolTip(fy["error"])
        else:
            self.fyers_label.setText("Fyers: not logged in")

        last = st.get("last_scan") or {}
        if last.get("finished_at") or last.get("started_at"):
            when = last.get("finished_at") or last.get("started_at")
            self.scan_label.setText(f"Last scan: {when} ({last.get('status')})")
        else:
            self.scan_label.setText("Last scan: none yet")

        sch = st.get("scheduler") or {}
        self.scheduler_label.setText(sch.get("message", "Scheduler: unknown"))
        running = bool(sch.get("running"))
        self.scheduler_button.blockSignals(True)
        self.scheduler_button.setChecked(running)
        self.scheduler_button.setText("Stop scheduler" if running else "Start scheduler")
        self.scheduler_button.blockSignals(False)

        self.db_label.setText(f"DB: {st.get('db_path', '?')}")
