@echo off
REM Start GPT-SoVITS api_v2 on 127.0.0.1:9880 (ASCII only, CRLF).
REM Only ONE process may own 9880: api_v2.py (this one) OR api.py (BandoriPet). Not both.
setlocal
set GSV=D:\GSV\GPT-SoVITS-v2pro-20250604-nvidia50
cd /d "%GSV%" || (echo [x] GSV folder not found: %GSV% & pause & exit /b 1)
set PATH=%GSV%\runtime;%PATH%
"%GSV%\runtime\python.exe" api_v2.py -a 127.0.0.1 -p 9880
if errorlevel 1 (echo [x] api_v2 exited with code %errorlevel% & pause)
endlocal
