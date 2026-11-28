@echo off
rem ===========================================================================
rem  MashiroPet one-time setup
rem  1) creates .venv (Python 3.12 required)
rem  2) installs requirements.txt
rem  3) runs tools\probe_env.py
rem  4) creates config.json from config.example.json when missing
rem  ASCII only on purpose (cmd.exe GBK codepage).
rem ===========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo [X] python not found in PATH.
    echo     Install Python 3.12 ^(64-bit^) from https://www.python.org/
    echo     and check "Add python.exe to PATH", then run setup.cmd again.
    pause
    exit /b 1
)

echo === python version ===
python --version

if not exist ".venv\Scripts\python.exe" (
    echo === creating .venv ===
    python -m venv .venv
    if errorlevel 1 (
        echo [X] failed to create .venv
        pause
        exit /b 1
    )
) else (
    echo === .venv already exists, skipping creation ===
)

set "PY=.venv\Scripts\python.exe"

echo === upgrading pip ===
"%PY%" -m pip install --upgrade pip
if errorlevel 1 (
    echo [X] pip upgrade failed - check network/proxy settings.
    pause
    exit /b 1
)

echo === installing requirements.txt (this can take several minutes) ===
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [X] dependency install failed.
    echo     If lupa fails to provide luajit21 on your platform, check:
    echo       - Python is 3.12 64-bit
    echo       - pip is up to date
    echo     Then re-run setup.cmd
    pause
    exit /b 1
)

echo === environment probe ===
"%PY%" tools\probe_env.py

if not exist "config.json" (
    if exist "config.example.json" (
        copy /y "config.example.json" "config.json" >nul
        echo [config] created config.json from config.example.json
    )
)

echo.
echo ============================================================
echo  setup finished.
echo  NEXT:
echo    1) put your Live2D models under resources\models_patched\mashiro\
echo       (see docs\SETUP.md - model assets are NOT distributed with this repo)
echo    2) fill YOUR OWN LLM API key (config.json is gitignored; never commit it):
echo         .venv\Scripts\python.exe tools\set_llm.py
echo       optional: models.models_dir / ASR / TTS - see docs\USER-GUIDE.md
echo    3) run:  run.cmd --ui --spawn-pet --voice
echo  logs: _data\logs\
echo ============================================================
pause
