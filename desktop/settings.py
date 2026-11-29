"""
Desktop settings, stored as JSON in %APPDATA%/Nirikshak/settings.json.

Secrets are NEVER stored here: the Fyers secret is read from .env only.
Only the fields of `Settings` are ever written, so an unexpected key (for
example a secret pasted into the file by hand) is dropped on the next save.
"""
import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Optional

APP_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "Nirikshak"
SETTINGS_FILE = APP_DIR / "settings.json"


@dataclass
class Settings:
    db_path: str = str(APP_DIR / "nirikshak.db")
    scan_interval_minutes: int = 5
    mode: str = "live"                    # "live" | "demo"
    fyers_app_id: str = ""
    fyers_redirect_uri: str = ""
    # Off by default: opening the app must never start real scans on its own.
    auto_start_scheduler: bool = False
    # Off by default: a sound when a scan creates a new high/critical alert.
    alert_sound: bool = False
    # Set once the first-launch "import ./sentinel_dev.db?" question was asked.
    legacy_import_offered: bool = False
    # Name recorded on every verdict written in the Review Queue / near-miss sampler.
    reviewer_name: str = ""


def _known(d: dict) -> dict:
    names = {f.name for f in fields(Settings)}
    return {k: v for k, v in d.items() if k in names}


def load_settings(path: Optional[Path] = None) -> Settings:
    path = Path(path or SETTINGS_FILE)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return Settings()
    s = Settings(**_known(data))
    if s.mode not in ("live", "demo"):
        s.mode = "live"
    return s


def save_settings(settings: Settings, path: Optional[Path] = None) -> None:
    path = Path(path or SETTINGS_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_known(asdict(settings)), indent=2), encoding="utf-8")


def apply_to_environment(settings: Settings) -> None:
    """
    Point the backend at the configured DB / mode / Fyers app before any
    app.* module is imported. An explicit DATABASE_URL env var still wins.
    """
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(settings.db_path)}")
    # Market store, ingest state and AI stores live beside the DB, not in the install folder.
    os.environ.setdefault("NIRIKSHAK_DATA_DIR", str(Path(settings.db_path).parent / "ai"))
    os.environ["SENTINEL_MODE"] = settings.mode
    if settings.fyers_app_id:
        os.environ["FYERS_APP_ID"] = settings.fyers_app_id
    if settings.fyers_redirect_uri:
        os.environ["FYERS_REDIRECT_URI"] = settings.fyers_redirect_uri
