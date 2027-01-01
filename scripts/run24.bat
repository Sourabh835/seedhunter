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
if defined TG_TOKEN if defined TG_CHAT %PYB% -c "from seedhunter import notify; notify.save_cfg({'telegram_bot_token': r'%TG_TOKEN%', 'telegram_chat_id': r'%TG_CHAT%'})"

:loop
echo.
echo == seedhunter block %DATE% %TIME% ^| workers %W% ==
%PYB% -u -m seedhunter.cli gen --weak
if exist data\corpus\lyrics_en.txt %PYB% -u -m seedhunter.cli gen --all-text --text data\corpus\lyrics_en.txt --limit 80000
%PYB% -u -m seedhunter.cli gen --remix 60000
%PYB% -u -m seedhunter.cli run --workers %W% --seconds 86400 --scope all --topup 500000 --shuffle
%PYB% -u -m seedhunter.cli verify --limit 500
timeout /t 5 /nobreak >nul
goto loop
