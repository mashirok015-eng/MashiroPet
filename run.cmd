@echo off
rem ===========================================================================
rem  MashiroPet launcher (double-click OK)
rem  All text is ASCII on purpose: cmd.exe parses .cmd in the OEM codepage
rem  (GBK here), so Chinese text inside a .cmd gets mangled and breaks parsing.
rem  No wmic either: it is removed on Windows 11.
rem
rem  FIRST RUN:
rem    1) run setup.cmd once (creates .venv and installs requirements.txt)
rem    2) copy config.example.json to config.json and edit it (or let this
rem       launcher create it for you on first start)
rem    3) see README.md and docs/SETUP.md for models / ASR / TTS / LLM setup
rem
rem  LOGS:
rem    host process writes its own UTF-8 log to _data\logs\run-YYYYMMDD-HHMMSS.log
rem    This launcher NEVER echoes log lines to the console: Windows console
rem    "selection mode" blocks writes and freezes the whole Qt app.
rem    Only stderr (pet child logs / uncaught tracebacks) is appended raw to
rem      _data\logs\console-<ts>.log
rem
rem  usage:
rem    run.cmd                    product form: tray + chat window + pet
rem    run.cmd --seconds 20       run 20s then exit (smoke)
rem    run.cmd --chat             terminal chat instead of the Qt UI
rem    run.cmd --no-tts           text only (no voice)
rem ===========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
    echo [X] .venv not found: %CD%\%PY%
    echo     run setup.cmd once to create the virtual environment, or:
    echo       python -m venv .venv
    echo       .venv\Scripts\python.exe -m pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

rem interpreter self-check: wrong interpreter is the #1 cause of instant exit
"%PY%" -c "import PySide6, OpenGL, lupa.luajit21" >nul 2>&1
if errorlevel 1 (
    echo [X] venv is missing deps ^(PySide6 / PyOpenGL / lupa^).
    echo     run:  setup.cmd   or   .venv\Scripts\python.exe -m pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

rem first-run config: config.json is gitignored, create it from the example
if not exist "config.json" (
    if exist "config.example.json" (
        copy /y "config.example.json" "config.json" >nul
        echo [config] config.json not found -^> created from config.example.json
        echo [config] edit it (LLM api_key / model paths) then run again.
    ) else (
        echo [X] config.json missing and config.example.json not found.
        pause
        exit /b 1
    )
)

rem API key hint: empty brain.api_key -> chat / memory / proactive will not work.
rem Everything stays local: config.json is gitignored and never shipped.
"%PY%" -c "import json,sys;d=json.load(open('config.json',encoding='utf-8'));sys.exit(0 if str((d.get('brain') or {}).get('api_key') or '').strip() else 1)" >nul 2>&1
if errorlevel 1 (
    echo.
    echo [config] brain.api_key is EMPTY - chat / memory / proactive will NOT work.
    echo [config] fill it with:  .venv\Scripts\python.exe tools\set_llm.py
    echo [config] guide: docs\USER-GUIDE.md section 6. config.json stays local and is gitignored.
    echo.
)

if not exist "_data\logs" mkdir "_data\logs"

rem ---------------------------------------------------------------------------
rem single instance guard: two copies = two floating pet windows stacked.
rem keep the powershell snippet free of inner double quotes (cmd.exe does not
rem treat \" as an escape) and filter by process NAME so this very powershell
rem process (whose command line contains the pattern) never matches itself.
rem ---------------------------------------------------------------------------
powershell -NoProfile -ExecutionPolicy Bypass -Command "if ((Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -match 'pet.main.py' }).Count -gt 0) { exit 1 } else { exit 0 }" >nul 2>&1
if errorlevel 1 (
    echo ============================================================
    echo  [X] another MashiroPet instance is ALREADY running.
    echo      Two copies will stack two pet windows on screen.
    echo.
    echo      Close the running one first:
    echo        - right-click the tray icon -^> Quit
    echo        - or, if you are sure nothing else uses it:
    echo            taskkill /F /IM python.exe
    echo ============================================================
    pause
    exit /b 2
)

rem ---------------------------------------------------------------------------
rem voice backend (GPT-SoVITS api_v2 on 127.0.0.1:9880, optional)
rem If the port is closed the app still runs, but only prints text.
rem Start TTS in its own window and wait (max 40s) for the port to bind.
rem ---------------------------------------------------------------------------
set "TTS_UP=0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 9880 -InformationLevel Quiet -WarningAction SilentlyContinue)) { exit 0 } else { exit 1 }" >nul 2>&1
if not errorlevel 1 set "TTS_UP=1"

if "%TTS_UP%"=="0" (
    echo [tts] 9880 not listening -^> starting start-tts.cmd in a new window
    echo [tts] model load takes about 20-60s; waiting up to 40s ...
    start "MashiroPet-tts" cmd /c ""%~dp0start-tts.cmd""
    powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=(Get-Date).AddSeconds(40); while ((Get-Date) -lt $d) { if (Test-NetConnection -ComputerName 127.0.0.1 -Port 9880 -InformationLevel Quiet -WarningAction SilentlyContinue) { exit 0 }; Start-Sleep -Seconds 2 }; exit 1"
    if errorlevel 1 (
        echo [tts] WARNING: not ready in 40s -^> text only for now; voice works once it is up.
    ) else (
        echo [tts] ready
    )
) else (
    echo [tts] 9880 already listening -^> using the running TTS service
)

rem ---------------------------------------------------------------------------
rem args
rem ---------------------------------------------------------------------------
set "PSARGS=%*"
if not defined PSARGS set "PSARGS=--ui --spawn-pet"

rem timestamp for the raw stderr capture file (host writes its own run-*.log)
set "TS="
for /f "usebackq delims=" %%i in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Date -Format yyyyMMdd-HHmmss"`) do set "TS=%%i"
if not defined TS set "TS=unknown"
set "CONLOG=%CD%\_data\logs\console-%TS%.log"

echo ============================================================
echo  MashiroPet starting...
echo  python  : %CD%\%PY%
echo  host log: %CD%\_data\logs\run-*.log  (UTF-8, written by host)
echo  stderr  : %CONLOG%
echo  stop    : close this window or Ctrl+C
echo.
echo  NOTE  : log lines are NOT echoed here on purpose.
echo          Windows console selection mode blocks writes and can freeze
echo          the GUI; press Esc if you ever drag-select this window.
echo ============================================================
echo.

rem stdout stays on the console (chat / READY line only); stderr is appended
rem raw (byte-level, no CP936 decode, no 120-char wrapping) to the capture file.
rem PYTHONIOENCODING keeps both host and pet stderr UTF-8 in that capture file.
set "PYTHONIOENCODING=utf-8"
"%PY%" -m host.main %PSARGS% 2>> "%CONLOG%"
set "RC=%ERRORLEVEL%"

echo.
if not "%RC%"=="0" (
    echo ============================================================
    echo  [X] exited with code %RC% -- window kept open on purpose.
    echo      host log : %CD%\_data\logs\run-*.log
    echo      stderr   : %CONLOG%
    echo ============================================================
    pause
    exit /b %RC%
)
echo  [ok] exited cleanly ^(code 0^).
echo       host log: %CD%\_data\logs\run-*.log
echo       stderr  : %CONLOG%
exit /b 0
