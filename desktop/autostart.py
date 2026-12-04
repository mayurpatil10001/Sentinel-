"""Start with Windows: one value under the current user's Run key (no admin rights, nothing else is written)."""
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
NAME = "Nirikshak"


def command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    root = Path(__file__).resolve().parents[1]
    exe = Path(sys.executable).with_name("pythonw.exe")          # no console window
    return (f'"{exe}" -c "import os, sys; os.chdir(r\'{root}\'); sys.path.insert(0, r\'{root}\'); '
            'from desktop.app import main; main()"')


def set_enabled(on: bool, key: str = RUN_KEY) -> None:
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
        if on:
            winreg.SetValueEx(k, NAME, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(k, NAME)
            except FileNotFoundError:
                pass
