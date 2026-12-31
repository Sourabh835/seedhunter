@echo off
setlocal
cd /d "%~dp0\.."
if not exist .venv\Scripts\python.exe (
  echo Run scripts\install.bat first.
  pause
  exit /b 1
)
set "W=%~1"
if "%W%"=="" set "W=2"
set "PYB=.venv\Scripts\python.exe"

:loop
echo.
echo == seedhunter block %DATE% %TIME% ^| workers %W% ==
%PYB% -u -m seedhunter.cli gen --weak
%PYB% -u -m seedhunter.cli run --workers %W% --seconds 86400 --scope all --topup 500000
%PYB% -u -m seedhunter.cli verify --limit 500
timeout /t 5 /nobreak >nul
goto loop
