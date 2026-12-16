@echo off
rem ===========================================================================
rem  start-tts.cmd -- auto-pair & launch Irodori-TTS v5 (127.0.0.1:8088)
rem  ASCII only: cmd.exe parses .cmd in the OEM codepage.
rem
rem  Double-click to start the Mashiro v5 voice service.
rem  First run auto-scans for:
rem    1) User's Irodori-TTS / Irodori-TTS-Server installation
rem    2) Mashiro v5 unified voice model pack (default: resources\tts\irodori-v5\)
rem  If not found, drag & drop the folder once and paths are saved to
rem  irodori-v5-paths.json for future runs.
rem
rem  Pass --reconfigure to re-select paths.
rem  Legacy GPT-SoVITS launcher is preserved in start-tts-gsv.cmd.
rem ===========================================================================
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "start-irodori-v5.ps1" (
    echo [X] start-irodori-v5.ps1 not found next to this file.
    echo     Keep start-irodori-v5.ps1 in the same folder as this .cmd and retry.
    pause
    exit /b 1
)

set "EXTRA_ARG="
if /i "%~1"=="--reconfigure" set "EXTRA_ARG=-Reconfigure"
if /i "%~1"=="-Reconfigure" set "EXTRA_ARG=-Reconfigure"

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-irodori-v5.ps1" %EXTRA_ARG%
set "RC=%ERRORLEVEL%"
exit /b %RC%
