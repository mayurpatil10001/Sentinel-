@echo off
REM Build the NIRIKSHAK desktop app (one-folder, Windows).
REM Output: dist\Nirikshak\Nirikshak.exe
REM Database, settings, logs and .env live in %APPDATA%\Nirikshak\ (not next to the exe).
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Creating .venv with Python 3.11...
  py -3.11 -m venv .venv || exit /b 1
)
.venv\Scripts\python.exe -m pip install -q -r requirements.txt -r requirements-desktop.txt -r requirements-build.txt || exit /b 1
.venv\Scripts\python.exe -m PyInstaller packaging\nirikshak.spec --noconfirm --distpath dist --workpath build || exit /b 1
echo.
echo Built: dist\Nirikshak\Nirikshak.exe
endlocal
