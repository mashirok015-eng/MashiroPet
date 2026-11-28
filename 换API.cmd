@echo off
rem ===========================================================================
rem  MashiroPet - change the LLM API key WITHOUT re-running the setup wizard.
rem  Reads API-KEY.txt (same folder) and writes brain.* into config.json.
rem  Works for both the portable build and the source checkout - no rebuild needed.
rem
rem  Usage: double-click this file, edit the opened API-KEY.txt, save, close
rem         Notepad, then restart MashiroPet.
rem  ASCII only: cmd.exe parses .cmd in the OEM codepage.
rem ===========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "set-api.ps1" (
    echo [X] set-api.ps1 not found next to this file.
    echo     Copy API-KEY.example.txt / set-api.ps1 / this .cmd into the
    echo     MashiroPet folder (the one containing MashiroPet.exe) and retry.
    pause
    exit /b 1
)
if not exist "API-KEY.example.txt" (
    echo [X] API-KEY.example.txt not found next to this file.
    pause
    exit /b 1
)

if not exist "API-KEY.txt" (
    copy /y "API-KEY.example.txt" "API-KEY.txt" >nul
    echo [i] API-KEY.txt created. Paste your key after API_KEY= and save.
)

echo Opening API-KEY.txt ...
start /wait notepad "API-KEY.txt"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0set-api.ps1" -NoPause
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (
    echo [OK] config.json updated. Close the running MashiroPet, then start it again
    echo      ^(run.cmd / run-voice.cmd, or 2-启动桌宠.cmd for the portable build^).
) else (
    echo [X] failed with exit code %RC% - see the message above.
)
pause
exit /b %RC%
