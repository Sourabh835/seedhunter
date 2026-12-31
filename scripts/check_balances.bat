@echo off
rem SeedHunter - Crypto Balance Checker (launches the desktop app, no console window)
setlocal
cd /d "%~dp0.."
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "scripts\balcheck_app.py" %*
  exit /b 0
)
if exist ".venv\Scripts\python.exe" (
  start "" ".venv\Scripts\python.exe" "scripts\balcheck_app.py" %*
  exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "scripts\balcheck_app.py" %*
) else (
  start "" python "scripts\balcheck_app.py" %*
)
