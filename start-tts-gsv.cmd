@echo off
rem ===========================================================================
rem  start-tts-gsv.cmd -- legacy GPT-SoVITS api_v2 launcher (port 9880)
rem  Kept as fallback for users who switch tts.backend to "gsv".
rem  Default TTS backend is now Irodori-TTS v5 (use start-tts.cmd / 3-启动语音.cmd).
rem ===========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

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
    echo [X] GPT-SoVITS runtime not found: %GSV_PY%
    echo     Set MASHIRO_GSV_DIR or edit GSV_DIR inside this file.
    pause
    exit /b 1
)
if not exist "%GSV_DIR%\api_v2.py" (
    echo [X] api_v2.py not found under %GSV_DIR%
    pause
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command "if ((Test-NetConnection -ComputerName 127.0.0.1 -Port 9880 -InformationLevel Quiet -WarningAction SilentlyContinue)) { exit 0 } else { exit 1 }" >nul 2>&1
if not errorlevel 1 (
    echo [OK] port 9880 is already listening -- GSV TTS is up.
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
