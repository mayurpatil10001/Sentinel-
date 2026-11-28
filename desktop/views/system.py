"""
System: engineering health (only numbers from a recorded test run), database
statistics, scheduler controls and recent scan runs.

Dropped from the HTML: the hardcoded "273 / 273 passed" and 125.62 s
fallbacks, "0% thread deadlock", "Zero leakage", "Aadhaar redaction", and
"6 of 6 engines online" (3 detectors need data no broker provides).
"""
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from app.services import scan_service, system_service
from desktop.views.base import BaseView
from desktop.widgets.common import StatTile, make_table

RUN_COLUMNS = [
    ("started_at", "Started (UTC)", "datetime"),
    ("mode", "Mode", "text"),
    ("status", "Status", "text"),
    ("symbols_scanned", "Symbols", "int"),
    ("symbols_failed", "Failed", "int"),
    ("detections", "Detections", "int"),
    ("alerts_created", "New alerts", "int"),
    ("alerts_updated", "Updated", "int"),
    ("error_summary", "Note", "text"),
]
TABLE_COLUMNS = [("table", "Table", "text"), ("rows", "Rows", "int")]


def system_snapshot(db) -> dict:
    from app.scheduler import scheduler_status
    return {
        "health": system_service.engineering_health(),
        "db": system_service.db_stats(db),
        "scheduler": scheduler_status(),
        "runs": scan_service.scan_runs(db, 50)["runs"],
        "mode": system_service.mode(),
    }


class SystemView(BaseView):
    key = "system"

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        title = QLabel("System")
        title.setObjectName("viewTitle")
        refresh = QPushButton("↻ Refresh")
        refresh.clicked.connect(self.refresh)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(refresh)

        self.t_tests = StatTile("Last recorded test run")
        self.t_db = StatTile("Database")
        self.t_sched = StatTile("Scheduler")
        self.t_mode = StatTile("Mode")
        tiles = QGridLayout()
        for i, t in enumerate((self.t_tests, self.t_db, self.t_sched, self.t_mode)):
            tiles.addWidget(t, 0, i)

        self.start_btn = QPushButton("Start scheduler")
        self.stop_btn = QPushButton("Stop scheduler")
        self.start_btn.clicked.connect(lambda: self.ctx.set_scheduler(True, after=self.refresh))
        self.stop_btn.clicked.connect(lambda: self.ctx.set_scheduler(False, after=self.refresh))
        self.sched_detail = QLabel("")
        self.sched_detail.setWordWrap(True)
        sched = QHBoxLayout()
        sched.addWidget(self.start_btn)
        sched.addWidget(self.stop_btn)
        sched.addWidget(self.sched_detail, 1)

        self.health_text = QPlainTextEdit()
        self.health_text.setReadOnly(True)
        self.health_text.setMaximumHeight(140)
        self.counts, self.counts_model, _ = make_table(TABLE_COLUMNS)
        self.runs, self.runs_model, _ = make_table(RUN_COLUMNS)
        lower = QHBoxLayout()
        lower.addWidget(self.counts, 1)
        lower.addWidget(self.runs, 3)

        layout = QVBoxLayout(self)
        layout.addLayout(head)
        layout.addLayout(tiles)
        layout.addLayout(sched)
        layout.addWidget(QLabel("Engineering health (from the last recorded test run)"))
        layout.addWidget(self.health_text)
        layout.addWidget(QLabel("Database tables  ·  recent scan runs"))
        layout.addLayout(lower, 1)
        self.tables = [("Database tables", self.counts), ("Scan runs", self.runs)]

    def refresh(self) -> None:
        self.load(system_snapshot, on_result=self._loaded)

    def _loaded(self, snap: dict) -> None:
        h = snap["health"]
        py = (h.get("runs") or {}).get("pytest") or {}
        if h.get("status") == "recorded" and py:
            self.t_tests.set(f"{py.get('passed')} passed · {py.get('failed')} failed",
                             f"recorded {str(h.get('recorded_at', '?'))[:19]} UTC · {py.get('duration_s')} s — "
                             "may be older than the code; see docs/STATUS.md", "#e3b341")
            self.health_text.setPlainText(
                f"Command: {py.get('command')}\nReturn code: {py.get('returncode')}\n"
                f"Recorded: {h.get('recorded_at')}\n\n"
                "This is the last run saved by dashboard/scripts/run_and_save_health.py; it may be older "
                "than the code. The latest measured run is in docs/STATUS.md.\n\n"
                + (py.get("raw_tail") or "")[-1500:]
            )
        else:
            self.t_tests.set("none recorded", h.get("message", ""))
            self.health_text.setPlainText(h.get("message") or h.get("error") or "No test run recorded.")

        db = snap["db"]
        size = db.get("size_bytes")
        self.t_db.set(db.get("dialect"), f"{db.get('database')} · "
                      f"{'—' if size is None else f'{size / 1_048_576:.1f} MB'} · journal {db.get('journal_mode')}")
        self.counts_model.set_rows([{"table": t, "rows": n} for t, n in db["row_counts"].items()])

        s = snap["scheduler"]
        self.t_sched.set(s["state"], s["message"])
        self.start_btn.setEnabled(not s["running"])
        self.stop_btn.setEnabled(s["running"])
        self.sched_detail.setText(
            f"Interval: {s['interval_minutes']} min · next run: {s.get('next_run') or '—'} · "
            f"scan lease: {s.get('lease_owner') or 'free'}"
        )
        self.runs_model.set_rows(snap["runs"])
        m = snap["mode"]
        self.t_mode.set(m["mode"].upper(), m["description"])
