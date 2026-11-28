# -*- mode: python ; coding: utf-8 -*-
r"""
PyInstaller spec — NIRIKSHAK desktop, one-folder Windows build.

    build_desktop.bat            (or)
    .venv\Scripts\python -m PyInstaller packaging\nirikshak.spec --noconfirm

Output: dist\Nirikshak\Nirikshak.exe (+ _internal\). The database, settings,
logs and the user's .env live in %APPDATA%\Nirikshak\, never next to the exe.
No QtWebEngine (PySide6-Essentials does not ship it).
"""
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

ROOT = Path(SPECPATH).resolve().parent

datas = [
    # read at runtime relative to the package layout (app/services/*.py → ../../)
    (str(ROOT / "backtest" / "results" / "*.json"), "backtest/results"),
    (str(ROOT / "backtest" / "REPORT.md"), "backtest"),
    (str(ROOT / "dashboard" / "data" / "*.json"), "dashboard/data"),
    (str(ROOT / "desktop" / "resources" / "dark.qss"), "desktop/resources"),
    (str(ROOT / "desktop" / "resources" / "nirikshak.ico"), "desktop/resources"),
    (str(ROOT / "desktop" / "resources" / "nirikshak.png"), "desktop/resources"),
    (str(ROOT / "config" / "nse_sources.yaml"), "config"),
    (str(ROOT / "config" / "calendar.yaml"), "config"),
    (str(ROOT / "config" / "profiles" / "*.yaml"), "config/profiles"),
] + copy_metadata("APScheduler")

a = Analysis(
    [str(ROOT / "desktop" / "__main__.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=[
        "apscheduler.schedulers.background",
        "apscheduler.triggers.interval",
        "apscheduler.executors.pool",
        "apscheduler.jobstores.memory",
        "app.security.access_log",
    ],
    excludes=[
        "tkinter", "matplotlib", "IPython", "pytest", "pytestqt", "sklearn",
        # scipy (~68 MB) is only imported by app/harm_estimation, which the
        # desktop app does not load; pandas merely references it optionally.
        # Remove this exclusion if a desktop screen starts using harm estimation.
        "scipy",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Nirikshak",
    console=False,
    icon=str(ROOT / "desktop" / "resources" / "nirikshak.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="Nirikshak")
