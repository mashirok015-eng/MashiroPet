@echo off
rem ===========================================================================
rem  start-tts.cmd -- auto-pair, diagnose, or one-click deploy Irodori-TTS v5
rem  ASCII only: cmd.exe parses .cmd in the OEM codepage.
rem
rem  Double-click to start the Mashiro v5 voice service (127.0.0.1:8088).
rem  - If Irodori-TTS-Server is not installed yet, press Enter once to
rem    auto-download & deploy Irodori-TTS-Server (v5 + CUDA/CPU, CN mirrors
rem    + optional local proxy, no manual Git/Python install required).
rem  - Rejects legacy Aratako/Irodori-TTS Release v4 or bare source zips with
rem    a clear Chinese diagnostic message.
rem
rem  Optional flags:
rem    --reconfigure   re-select paths or trigger one-click deployment
rem    --auto-install  jump directly into one-click server deployment
rem ===========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "start-irodori-v5.ps1" (
    echo [X] start-irodori-v5.ps1 not found next to this file.
    echo     Keep start-irodori-v5.ps1 in the same folder as this .cmd and retry.
    pause
    exit /b 1
)

set "EXTRA_ARGS="
:parse_args
if "%~1"=="" goto :run_ps
if /i "%~1"=="--reconfigure" set "EXTRA_ARGS=%EXTRA_ARGS% -Reconfigure"
if /i "%~1"=="-Reconfigure" set "EXTRA_ARGS=%EXTRA_ARGS% -Reconfigure"
if /i "%~1"=="--auto-install" set "EXTRA_ARGS=%EXTRA_ARGS% -AutoInstall"
if /i "%~1"=="-AutoInstall" set "EXTRA_ARGS=%EXTRA_ARGS% -AutoInstall"
shift
goto :parse_args

:run_ps
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-irodori-v5.ps1" %EXTRA_ARGS%
set "RC=%ERRORLEVEL%"
exit /b %RC%
