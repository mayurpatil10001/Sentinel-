"""
Status state for the main window. The slim 24 px status bar shows the DB path, last scan and scan lease; the
clock / NSE session, mode, Fyers and scheduler widgets live here too but are shown as chips in the top bar.
"""
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QStatusBar


def _parse_utc(value):
    from datetime import datetime, timezone
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).rstrip("Z")).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def describe_scan(last: dict) -> str:
    """'HH:MM:SS IST (mode, status, 12.3s)' from a scan_status dict — real DB times only."""
    import pytz
    started, finished = _parse_utc(last.get("started_at")), _parse_utc(last.get("finished_at"))
    when = (finished or started).astimezone(pytz.timezone("Asia/Kolkata"))
    bits = [last.get("mode"), last.get("status")]
    if started and finished:
        secs = (finished - started).total_seconds()
        bits.append(f"{secs:.1f}s" if secs < 60 else f"{secs / 60:.1f}m")
    return f"{when:%Y-%m-%d %H:%M:%S} IST (" + ", ".join(b for b in bits if b) + ")"


def session_text(now_ist) -> str:
    """IST clock + whether the NSE continuous session (Mon–Fri 09:15–15:30) is on. Holidays not known."""
    open_ = now_ist.weekday() < 5 and (9, 15) <= (now_ist.hour, now_ist.minute) < (15, 30)
    return f"{now_ist:%H:%M:%S} IST · " + ("NSE session open" if open_ else "NSE closed (09:15–15:30 IST Mon–Fri)")


def session_state(now_ist) -> tuple:
    """('OPEN' | 'PRE-OPEN' | 'CLOSED', chip state) for Mon–Fri 09:00–09:15 pre-open, 09:15–15:30 open."""
    hm = (now_ist.hour, now_ist.minute)
    if now_ist.weekday() < 5 and (9, 15) <= hm < (15, 30):
        return "OPEN", "ok"
    if now_ist.weekday() < 5 and (9, 0) <= hm < (9, 15):
        return "PRE-OPEN", "warn"
    return "CLOSED", ""


def _state(w, state: str) -> None:
    w.setProperty("state", state)
    w.style().unpolish(w)
    w.style().polish(w)


class AppStatusBar(QStatusBar):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        # chips (placed in the top bar by the main window)
        self.clock_label = QLabel("")
        self.clock_label.setToolTip("NSE continuous session Mon–Fri 09:15–15:30 IST. Exchange holidays are not "
                                    "known to the app.")
        self.mode_label = QLabel()
        self.fyers_button = QPushButton("Fyers ✕")
        self.fyers_button.setToolTip("Log in to Fyers (live quotes, candles and option chains).")
        self.scheduler_button = QPushButton("Scheduler ■")
        self.scheduler_button.setCheckable(True)
        self.scheduler_button.setToolTip(
            "Scheduled scans only run while this is on. Off by default; "
            "change 'Auto-start scheduler' in Settings."
        )
        self.fyers_label = QLabel("Fyers: …")        # detail kept for the chip tooltip
        # the slim bar itself
        self.db_label = QLabel()
        self.scan_label = QLabel("Last scan: …")
        self.scheduler_label = QLabel("Scheduler …")
        self.addWidget(self.db_label)
        self.addWidget(self.scan_label)
        self.presentation_button = QCheckBox("Presentation mode")
        self.presentation_button.setToolTip("Replace every person and company name with a token (ENT-…). Stock symbols stay. Ctrl+Shift+P")
        self.addPermanentWidget(self.scheduler_label)
        self.addPermanentWidget(self.presentation_button)

    def chips(self) -> list:
        return [self.clock_label, self.mode_label, self.fyers_button, self.scheduler_button]

    def tick(self, now_ist=None) -> None:
        from datetime import datetime
        import pytz
        now = now_ist or datetime.now(pytz.timezone("Asia/Kolkata"))
        label, state = session_state(now)
        self.clock_label.setText(f"● NSE {label}  {now:%H:%M} IST")
        _state(self.clock_label, state)

    def set_mode(self, mode: str) -> None:
        live = mode == "live"
        self.mode_label.setText("LIVE" if live else "DEMO")
        self.mode_label.setToolTip(
            "LIVE: real Fyers data only." if live
            else "DEMO: synthetic sample data. Nothing here is a real detection."
        )
        _state(self.mode_label, "teal" if live else "warn")

    def update_status(self, st: dict) -> None:
        self.set_mode(st.get("mode", "live"))

        fy = st.get("fyers") or {}
        if fy.get("token_valid"):
            self.fyers_label.setText(f"Fyers: connected ({fy.get('token_date') or 'today'})")
            self.fyers_button.setText("Fyers ✓")
            _state(self.fyers_button, "ok")
            self.fyers_button.setToolTip("Fyers session active today — click to re-authenticate.")
        else:
            self.fyers_label.setText("Fyers: unavailable" if fy.get("error") else "Fyers: not logged in")
            self.fyers_button.setText("Fyers ✕")
            _state(self.fyers_button, "bad")
            self.fyers_button.setToolTip((fy.get("error") or "Not logged in") + " — click to log in.")

        last = st.get("last_scan") or {}
        if last.get("finished_at") or last.get("started_at"):
            self.scan_label.setText(f"Last scan: {describe_scan(last)}")
        else:
            self.scan_label.setText("Last scan: none yet")

        sch = st.get("scheduler") or {}
        self.scheduler_label.setText(sch.get("message", "Scheduler: unknown"))
        running = bool(sch.get("running"))
        self.scheduler_button.blockSignals(True)
        self.scheduler_button.setChecked(running)
        self.scheduler_button.setText("Scheduler ▶" if running else "Scheduler ■")
        _state(self.scheduler_button, "ok" if running else "")
        self.scheduler_button.blockSignals(False)

        self.db_label.setText(f"DB: {st.get('db_path', '?')}")
