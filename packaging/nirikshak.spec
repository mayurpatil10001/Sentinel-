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

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

ROOT = Path(SPECPATH).resolve().parent

datas = [
    # read at runtime relative to the package layout (app/services/*.py → ../../)
    (str(ROOT / "backtest" / "results" / "*.json"), "backtest/results"),
    (str(ROOT / "backtest" / "REPORT.md"), "backtest"),
    (str(ROOT / "dashboard" / "data" / "*.json"), "dashboard/data"),
    (str(ROOT / "desktop" / "resources" / "fonts" / "*"), "desktop/resources/fonts"),     # Inter, JetBrains Mono (OFL)
    (str(ROOT / "desktop" / "resources" / "icons" / "*"), "desktop/resources/icons"),     # Lucide (ISC)
    (str(ROOT / "desktop" / "resources" / "nirikshak.ico"), "desktop/resources"),
    (str(ROOT / "desktop" / "resources" / "nirikshak.png"), "desktop/resources"),
    (str(ROOT / "config" / "nse_sources.yaml"), "config"),
    (str(ROOT / "config" / "calendar.yaml"), "config"),
    (str(ROOT / "config" / "daily_loop.yaml"), "config"),
    (str(ROOT / "config" / "profiles" / "*.yaml"), "config/profiles"),
] + copy_metadata("APScheduler")

a = Analysis(
    [str(ROOT / "desktop" / "__main__.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=[
        "apscheduler.schedulers.background",
        "duckdb", "pyarrow", "pyarrow.parquet",
        # config/profiles/*.yaml name adapters as "module:Class", loaded with importlib — invisible to PyInstaller
        *collect_submodules("app.platform"),
        "apscheduler.triggers.interval",
        "apscheduler.executors.pool",
        "apscheduler.jobstores.memory",
        "app.security.access_log",
    ],
    excludes=[
        "tkinter", "matplotlib", "IPython", "pytest", "pytestqt", "sklearn",
        # app/ uses neither: the event study's OLS and t-distribution are NumPy
        # (app/harm_estimation/_stats.py); pandas only references scipy optionally.
        "scipy", "statsmodels",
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
