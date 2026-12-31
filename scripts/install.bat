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
    echo [1/5] updating existing install from ZIP ^(git not found^)
  ) else (
    echo [1/5] git not found - downloading ZIP
    if exist "%DIR%" rmdir /s /q "%DIR%"
    mkdir "%DIR%"
  )
  curl -L --retry 3 -o "%TEMP%\seedhunter.zip" "%ZIP%"
  if errorlevel 1 (
    powershell -NoProfile -Command "Invoke-WebRequest -Uri '%ZIP%' -OutFile \"$env:TEMP%\seedhunter.zip\""
    if errorlevel 1 goto :fail
  )
  "%SystemRoot%\System32\tar.exe" -xf "%TEMP%\seedhunter.zip" -C "%DIR%" --strip-components 1
  if errorlevel 1 (
    powershell -NoProfile -Command "Expand-Archive -Force \"$env:TEMP%\seedhunter.zip\" \"$env:TEMP%\shzip\"; Move-Item \"$env:TEMP%\shzip\seedhunter-main\*\" '%DIR%' -Force -Recurse"
    if errorlevel 1 goto :fail
  )
)
cd /d "%DIR%"

if not exist .venv (
  echo [2/5] creating virtualenv
  %PY% -m venv .venv
  if errorlevel 1 goto :fail
)
set "PYB=.venv\Scripts\python.exe"
%PYB% -m pip --version >nul 2>nul
if errorlevel 1 (
  echo [2/5] pip missing in virtualenv - bootstrapping it
  %PYB% -m ensurepip --upgrade >nul 2>nul
)
%PYB% -m pip install -q --upgrade pip
%PYB% -m pip install -q -e .
if errorlevel 1 goto :fail

if not exist data\filters mkdir data\filters
echo [3/5] downloading funded-address filters: btc 223 MB, eth 14 MB, ltc 29 MB, doge 29 MB ...
%PYB% scripts\get_filters.py --scope all
if errorlevel 1 goto :fail
echo [4/5] filters verified (sha256)

echo [5/5] starting hunt - live output below ^(Ctrl+C to stop^)
call scripts\run24.bat 2
pause
exit /b 0

:fail
echo.
echo Setup failed. Check the message above.
pause
exit /b 1