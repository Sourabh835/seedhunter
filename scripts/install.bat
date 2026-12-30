@echo off
setlocal
title SeedHunter - one click setup
set "REPO=https://github.com/saadahmed63847-gif/seedhunter.git"
set "DIR=%USERPROFILE%\seedhunter"

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")

if not exist "%DIR%\.git" (
  echo [1/5] cloning %REPO%
  git clone --depth 1 "%REPO%" "%DIR%"
  if errorlevel 1 goto :fail
) else (
  echo [1/5] updating existing checkout
  git -C "%DIR%" pull --ff-only
)
cd /d "%DIR%"

if not exist .venv (
  echo [2/5] creating virtualenv
  %PY% -m venv .venv
  if errorlevel 1 goto :fail
)
set "PYB=.venv\Scripts\python.exe"
%PYB% -m pip install -q --upgrade pip
%PYB% -m pip install -q -e .
if errorlevel 1 goto :fail

if not exist data\filters\btc_funded.npy (
  echo [3/5] downloading 223 MB funded-address filter ...
  curl -L --retry 3 -o data\filters\btc_funded.npy "https://github.com/saadahmed63847-gif/seedhunter/releases/download/filters-v1/btc_funded.npy"
  curl -sL -o data\filters\btc_funded.npy.json "https://github.com/saadahmed63847-gif/seedhunter/releases/download/filters-v1/btc_funded.npy.json"
)
echo [4/5] verifying filter sha256
%PYB% -c "import hashlib,sys; e=open('scripts/filters.sha256').read().split()[0]; g=hashlib.sha256(open('data/filters/btc_funded.npy','rb').read()).hexdigest(); print('filter sha256', 'OK' if e==g else 'MISMATCH'); sys.exit(0 if e==g else 1)"
if errorlevel 1 (
  echo Delete data\filters and run this file again.
  goto :fail
)

echo [5/5] starting dashboard at http://127.0.0.1:8000
start "" "http://127.0.0.1:8000"
%PYB% -m seedhunter.cli dash --run --workers 2
pause
exit /b 0

:fail
echo.
echo Setup failed. Check the message above.
pause
exit /b 1
