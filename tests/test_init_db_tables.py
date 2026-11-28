"""
init_db() on a fresh database creates every table, including
evidence_access_log (defined in app/security/access_log.py). Run in a
subprocess so earlier imports in this test session can't mask the bug.
"""
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def test_fresh_db_gets_evidence_access_log(tmp_path):
    db = tmp_path / "fresh.db"
    code = (
        "from sqlalchemy import create_engine, inspect\n"
        "from app.db.session import init_db\n"
        f"e = create_engine(r'sqlite:///{db}')\n"
        "init_db(e)\n"
        "print(sorted(inspect(e).get_table_names()))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True, check=True)
    tables = out.stdout
    for t in ("evidence_access_log", "alerts", "instruments", "scan_runs", "scheduler_lock"):
        assert t in tables, (t, tables, out.stderr)
