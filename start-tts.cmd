@echo off
rem ===========================================================================
rem  start-tts.cmd -- launch GPT-SoVITS api_v2 (voice output backend)
rem  ASCII only: cmd.exe parses .cmd in the OEM codepage (GBK here); Chinese
rem  text inside a .cmd gets mangled and breaks parsing.
rem
rem  Double-click once (or let run.cmd auto-start it).
rem  Keep this window open while you want voice; close it to stop TTS.
rem  The app degrades to text-only when 9880 is closed, so order does not matter.
rem
rem  CONFIGURE: set GSV_DIR to your GPT-SoVITS install (v2 / v2Pro), or set the
rem  environment variable MASHIRO_GSV_DIR before running.
rem  Expected layout: %GSV_DIR%\runtime\python.exe and %GSV_DIR%\api_v2.py
rem ===========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

rem GSV_DIR resolution order:
rem   env MASHIRO_GSV_DIR > gsv-dir.txt (written by setup wizard) > auto-scan D:\GSV\* > default
if defined MASHIRO_GSV_DIR set "GSV_DIR=%MASHIRO_GSV_DIR%"
if not defined GSV_DIR if exist "%~dp0gsv-dir.txt" set /p GSV_DIR=<"%~dp0gsv-dir.txt"
if not defined GSV_DIR (
    for /d %%D in ("D:\GSV\*") do (
        if exist "%%~fD\runtime\python.exe" (
            if exist "%%~fD\api_v2.py" (
                set "GSV_DIR=%%~fD"
                goto :gsv_found
            )
        )
    )
)
:gsv_found
if not defined GSV_DIR set "GSV_DIR=D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50"

set "GSV_PY=%GSV_DIR%\runtime\python.exe"

if not exist "%GSV_PY%" (
    echo [X] GPT-SoVITS runtime not found:
    echo     %GSV_PY%
    echo.
    echo     Install GPT-SoVITS v2/v2Pro and either:
    echo       - edit GSV_DIR inside this file, or
    echo       - set the environment variable MASHIRO_GSV_DIR
    echo     See docs/SETUP.md ^(TTS section^).
    pause
    exit /b 1
)
if not exist "%GSV_DIR%\api_v2.py" (
    echo [X] api_v2.py not found under %GSV_DIR%
    echo     Point GSV_DIR at the GPT-SoVITS root directory.
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 9880 -InformationLevel Quiet -WarningAction SilentlyContinue)) { exit 0 } else { exit 1 }" >nul 2>&1
if not errorlevel 1 (
    echo [OK] port 9880 is already listening -- TTS is up, nothing to do.
    timeout /t 3 >nul
    exit /b 0
)

echo ============================================================
echo  starting GPT-SoVITS api_v2 on 127.0.0.1:9880
echo  keep this window open while you want voice output
echo  close it (or Ctrl+C) to stop TTS
echo ============================================================
cd /d "%GSV_DIR%"
"%GSV_PY%" api_v2.py -a 127.0.0.1 -p 9880
set "RC=%ERRORLEVEL%"
echo.
echo [tts] api_v2 exited with code %RC%
pause
exit /b %RC%
