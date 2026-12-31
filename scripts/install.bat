@echo off
setlocal
title SeedHunter - one click setup
set "REPO=https://github.com/saadahmed63847-gif/seedhunter.git"
set "ZIP=https://github.com/saadahmed63847-gif/seedhunter/archive/refs/heads/main.zip"
set "DIR=%USERPROFILE%\seedhunter"
set "FAIL="

where py >nul 2>nul
if %errorlevel%==0 (set "PY=py -3") else (set "PY=python")
%PY% --version >nul 2>nul
if errorlevel 1 (
  echo Python 3 not found. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  goto :fail
)

where git >nul 2>nul
if %errorlevel%==0 (set "GIT=1") else (set "GIT=")

if defined GIT (
  if not exist "%DIR%\.git" (
    echo [1/5] cloning repo
    git clone --depth 1 "%REPO%" "%DIR%"
    if errorlevel 1 goto :fail
  ) else (
    echo [1/5] updating existing checkout
    git -C "%DIR%" pull --ff-only
  )
) else (
  if exist "%DIR%\.venv\Scripts\python.exe" (
    echo [1/5] already installed at %DIR% ^(git not found, skipping update^)
  ) else (
    echo [1/5] git not found - downloading ZIP
    if exist "%DIR%" rmdir /s /q "%DIR%"
    mkdir "%DIR%"
    curl -L --retry 3 -o "%TEMP%\seedhunter.zip" "%ZIP%"
    if errorlevel 1 (
      powershell -NoProfile -Command "Invoke-WebRequest -Uri '%ZIP%' -OutFile \"$env:TEMP\seedhunter.zip\""
      if errorlevel 1 goto :fail
    )
    "%SystemRoot%\System32\tar.exe" -xf "%TEMP%\seedhunter.zip" -C "%DIR%" --strip-components 1
    if errorlevel 1 (
      powershell -NoProfile -Command "Expand-Archive -Force \"$env:TEMP\seedhunter.zip\" \"$env:TEMP\shzip\"; Move-Item \"$env:TEMP\shzip\seedhunter-main\*\" '%DIR%' -Force -Recurse"
      if errorlevel 1 goto :fail
    )
  )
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

if not exist data\filters mkdir data\filters
if not exist data\filters\btc_funded.npy (
  echo [3/5] downloading 223 MB funded-address filter ...
  %PYB% -c "import urllib.request as u; u.urlretrieve('https://github.com/saadahmed63847-gif/seedhunter/releases/download/filters-v1/btc_funded.npy', 'data/filters/btc_funded.npy'); u.urlretrieve('https://github.com/saadahmed63847-gif/seedhunter/releases/download/filters-v1/btc_funded.npy.json', 'data/filters/btc_funded.npy.json')"
  if errorlevel 1 goto :fail
)
echo [4/5] verifying filter sha256
%PYB% -c "import hashlib,sys; e=open('scripts/filters.sha256').read().split()[0]; g=hashlib.sha256(open('data/filters/btc_funded.npy','rb').read()).hexdigest(); print('filter sha256', 'OK' if e==g else 'MISMATCH'); sys.exit(0 if e==g else 1)"
if errorlevel 1 (
  echo Delete data\filters and run this file again.
  goto :fail
)

echo [5/5] starting hunt - live output below ^(Ctrl+C to stop^)
call scripts\run24.bat 2
pause
exit /b 0

:fail
echo.
echo Setup failed. Check the message above.
pause
exit /b 1