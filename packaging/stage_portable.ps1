#requires -Version 5.1
<#
.SYNOPSIS
  Stage a PyInstaller onedir build into a GitHub-Release-ready portable folder + zip.

.DESCRIPTION
  Input : dist\portable\MashiroPet\  (MashiroPet.exe / MashiroPetPet.exe / MashiroPetSetup.exe / _internal)
  Output: dist\portable\MashiroPet-portable\ (exe + external resources/config skeleton/guide/launchers)
          dist\release\MashiroPet-<version>-win64-portable.zip

  External resources are STAGED ONLY AS SKELETON: persona/assets that ship with the repo go in;
  models / voice weights / reference audio / ASR binaries are NOT included (licensing + size);
  users import them with MashiroPetSetup.exe from release assets.

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\stage_portable.ps1 -Version 1.0.0
#>
param(
    [string]$AppDir = "dist\portable\MashiroPet",
    [string]$StageDir = "dist\portable\MashiroPet-portable",
    [string]$OutDir = "dist\release",
    [string]$Version = "1.0.0",
    [switch]$NoZip
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent (Split-Path -Parent $PSCommandPath)  # repo root (packaging\..\..)
Set-Location $Root
Write-Host "root     : $Root"

function Need([string]$Path, [string]$What) {
    if (-not (Test-Path -LiteralPath $Path)) { throw "missing $What : $Path" }
}

Need $AppDir "PyInstaller app dir"
Need (Join-Path $AppDir "MashiroPet.exe") "MashiroPet.exe"
Need (Join-Path $AppDir "MashiroPetPet.exe") "MashiroPetPet.exe"
Need (Join-Path $AppDir "MashiroPetSetup.exe") "MashiroPetSetup.exe"

# 1) fresh stage dir
if (Test-Path -LiteralPath $StageDir) { Remove-Item -LiteralPath $StageDir -Recurse -Force }
New-Item -ItemType Directory -Path $StageDir | Out-Null
Write-Host "stage    : $StageDir"

# 2) copy onedir build (exe + _internal)
robocopy $AppDir $StageDir /E /NFL /NDL /NJH /NJS /R:1 /W:1 | Out-Null
Write-Host "copied app files"

# 3) external resources skeleton (no models / no voice weights / no ASR / no personal files)
$resSrc = Join-Path $Root "resources"
$resDst = Join-Path $StageDir "resources"
$allowed = @(
    "characters", "proactive", "senses",
    "band.json", "motion_glossary.json", "outfit.json", "prompt.json"
)
New-Item -ItemType Directory -Path $resDst -Force | Out-Null
foreach ($item in $allowed) {
    $src = Join-Path $resSrc $item
    if (Test-Path -LiteralPath $src) {
        Copy-Item -LiteralPath $src -Destination $resDst -Recurse -Force
    }
}
# tts: only config templates/specs, never weights or voices.json
$ttsDst = Join-Path $resDst "tts"
New-Item -ItemType Directory -Path $ttsDst -Force | Out-Null
foreach ($item in @("spec", "tools", "README.md", "VOICE-POLICY.md", "gsv-provider.json", "voices.example.json")) {
    $src = Join-Path $resSrc "tts\$item"
    if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination $ttsDst -Recurse -Force }
}
# asr: bundle the small VAD + KWS models (silero MIT + sherpa kws); weights/runtime are user-imported/downloaded.
$asrSrc = Join-Path $resSrc "asr"
$asrDst = Join-Path $resDst "asr"
if (Test-Path -LiteralPath $asrSrc) {
    New-Item -ItemType Directory -Path $asrDst -Force | Out-Null
    foreach ($item in @("silero-vad", "sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01")) {
        $src = Join-Path $asrSrc $item
        if (Test-Path -LiteralPath $src) {
            Copy-Item -LiteralPath $src -Destination (Join-Path $asrDst $item) -Recurse -Force
            Write-Host "staged asr model: $item"
        }
    }
}
# empty-ish data dirs so first run has a writable layout
foreach ($item in @("_data\logs", "data")) {
    New-Item -ItemType Directory -Path (Join-Path $StageDir $item) -Force | Out-Null
}
Write-Host "staged resources skeleton"

# 4) docs / license / config template
#    Ship only the SHORT user guide (docs/PORTABLE-GUIDE.md -> 使用说明.md).
Copy-Item -LiteralPath (Join-Path $Root "docs\PORTABLE-GUIDE.md") -Destination (Join-Path $StageDir "使用说明.md") -Force
foreach ($doc in @("LICENSE", "NOTICE.md", "config.example.json")) {
    $src = Join-Path $Root $doc
    if (Test-Path -LiteralPath $src) { Copy-Item -LiteralPath $src -Destination $StageDir -Force }
}
Write-Host "staged docs/config"

# 5) launchers (Chinese filenames for clarity; content ASCII)
$setupCmd = @'
@echo off
cd /d "%~dp0"
if not exist "MashiroPetSetup.exe" (echo [X] MashiroPetSetup.exe not found & pause & exit /b 1)
start "" "MashiroPetSetup.exe"
'@
Set-Content -LiteralPath (Join-Path $StageDir "1-首次配置.cmd") -Value $setupCmd -Encoding ASCII

$startCmd = @'
@echo off
cd /d "%~dp0"
if not exist "MashiroPet.exe" (echo [X] MashiroPet.exe not found & pause & exit /b 1)
tasklist /FI "IMAGENAME eq MashiroPet.exe" 2>nul | find /I "MashiroPet.exe" >nul
if not errorlevel 1 (
    echo [hint] MashiroPet is ALREADY running. Check the tray icon / taskbar.
    echo        Quit the old instance first: tray or pet right-click -^> Quit.
    pause
    exit /b 2
)
if not exist "resources\models_patched\mashiro" (
    echo [hint] Model pack not imported yet. Run 1-she-zhi.cmd (first setup) first.
    pause
    exit /b 1
)
set "VOICE="
if exist "asr-enabled.txt" set "VOICE=--voice"
if defined VOICE (
    start "" "MashiroPet.exe" --ui --spawn-pet --voice
) else (
    start "" "MashiroPet.exe" --ui --spawn-pet
)
echo.
echo [ok] launching... waiting 5 seconds to confirm.
timeout /t 5 >nul
tasklist /FI "IMAGENAME eq MashiroPet.exe" 2>nul | find /I "MashiroPet.exe" >nul
if errorlevel 1 (
    echo [X] MashiroPet did not start. Send the newest _data\logs\run-*.log to the developer.
    pause
    exit /b 3
)
echo [ok] running. If no pet is visible, check the tray icon / taskbar.
timeout /t 3 >nul
'@
Set-Content -LiteralPath (Join-Path $StageDir "2-启动桌宠.cmd") -Value $startCmd -Encoding ASCII

if (Test-Path -LiteralPath (Join-Path $Root "start-tts.cmd")) {
    Copy-Item -LiteralPath (Join-Path $Root "start-tts.cmd") -Destination (Join-Path $StageDir "3-启动语音.cmd") -Force
}
Write-Host "launchers written"

# 5b) API-key changer (change LLM key later without re-running the setup wizard)
#     API-KEY.example.txt + set-api.ps1 + 4-换API.cmd live next to MashiroPet.exe;
#     the .cmd writes brain.* into config.json (no rebuild needed).
foreach ($f in @("API-KEY.example.txt", "set-api.ps1")) {
    $src = Join-Path $Root $f
    if (-not (Test-Path -LiteralPath $src)) { throw "missing $f : $src" }
    Copy-Item -LiteralPath $src -Destination $StageDir -Force
}
$apiCmdSrc = Join-Path $Root "换API.cmd"
if (-not (Test-Path -LiteralPath $apiCmdSrc)) { throw "missing 换API.cmd : $apiCmdSrc" }
Copy-Item -LiteralPath $apiCmdSrc -Destination (Join-Path $StageDir "4-换API.cmd") -Force
Write-Host "api-key changer staged"

# 6) zip
$stageMb = [math]::Round(((Get-ChildItem $StageDir -Recurse -File | Measure-Object Length -Sum).Sum) / 1MB, 1)
Write-Host "stage size: $stageMb MB"
if (-not $NoZip) {
    if ([System.IO.Path]::IsPathRooted($OutDir)) { $outAbs = $OutDir } else { $outAbs = Join-Path $Root $OutDir }
    if (-not (Test-Path -LiteralPath $outAbs)) { New-Item -ItemType Directory -Path $outAbs -Force | Out-Null }
    $zip = Join-Path $outAbs "MashiroPet-$Version-win64-portable.zip"
    if (Test-Path -LiteralPath $zip) { Remove-Item -LiteralPath $zip -Force }
    Write-Host "zipping -> $zip ..."
    # Use Python zipfile (UTF-8 entry names). Windows tar.exe writes ANSI names and
    # breaks Chinese launcher/guide names on other machines.
    $py = Join-Path $Root ".venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $py)) { throw "python venv not found: $py" }
    & $py (Join-Path $Root "packaging\make_zip.py") $StageDir $zip
    if ($LASTEXITCODE -ne 0) { throw "python zip failed (exit $LASTEXITCODE)" }
    $zipMb = [math]::Round((Get-Item -LiteralPath $zip).Length / 1MB, 1)
    Write-Host "zip done: $zip ($zipMb MB)"

    # 6b) verify the archive BEFORE handing it out (CRC errors are silent otherwise)
    $verified = $false
    $seven = @(
        (Join-Path $env:ProgramFiles "7-Zip\7z.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "7-Zip\7z.exe")
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
    if ($seven) {
        $test = & $seven t $zip 2>&1
        if ($LASTEXITCODE -eq 0 -and (($test | Out-String) -match 'Everything is Ok')) {
            $verified = $true
            Write-Host "zip verified by 7-Zip: OK"
        }
    }
    if (-not $verified) {
        $py = Join-Path $Root ".venv\Scripts\python.exe"
        if (Test-Path -LiteralPath $py) {
            & $py -c "import sys,zipfile; bad=zipfile.ZipFile(sys.argv[1]).testzip(); print('ZIP_OK' if bad is None else ('ZIP_BAD '+bad)); sys.exit(0 if bad is None else 1)" $zip
            if ($LASTEXITCODE -eq 0) {
                $verified = $true
                Write-Host "zip verified by python zipfile: OK"
            }
        }
    }
    if (-not $verified) { throw "zip verification FAILED: $zip" }
}
Write-Host "OK"
