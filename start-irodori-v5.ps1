#requires -Version 5.1
<#
.SYNOPSIS
  Auto-pair and launch the local Irodori-TTS v5 OpenAI-compatible server (127.0.0.1:8088)
  for MashiroPet, combining the user's Irodori-TTS engine with the Mashiro v5 voice model pack.

.DESCRIPTION
  NOTE: Keep this file ASCII-only (Windows PowerShell 5.1 parses BOM-less UTF-8 as ANSI).
  Auto-discovers:
    1) User's Irodori-TTS / Irodori-TTS-Server directory (.venv + irodori_openai_tts)
    2) Mashiro v5 unified voice model pack:
         - mashiro_v5_lora1500/model.safetensors (+ tokenizer files)
         - Semantic-DACVAE-Japanese-32dim/weights.pth
         - voices/ (mashiro.wav + voices.json)
  If not found automatically, prompts the user to drag-and-drop the folder once and saves
  the paths to irodori-v5-paths.json (next to this script, gitignored).
  Also aligns MashiroPet config.json (tts.backend = "irodori-v5", tts.endpoint = http://127.0.0.1:8088).

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\start-irodori-v5.ps1

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\start-irodori-v5.ps1 -DryRun -NonInteractive
#>
param(
    [string]$Root = "",
    [string]$IrodoriDir = "",
    [string]$ModelDir = "",
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8088,
    [string]$Precision = "bf16",
    [string]$Device = "cuda",
    [switch]$Reconfigure,
    [switch]$DryRun,
    [switch]$NonInteractive,
    [switch]$SkipConfigSync,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"

if (-not $Root) { $Root = Split-Path -Parent $PSCommandPath }
$Root = [System.IO.Path]::GetFullPath($Root)
$ParentRoot = Split-Path -Parent $Root
$PathsFile = Join-Path $Root "irodori-v5-paths.json"
$ConfigPath = Join-Path $Root "config.json"

function Exit-Fail([string]$Message) {
    Write-Host "[X] $Message" -ForegroundColor Red
    if (-not $NoPause -and -not $NonInteractive) {
        Write-Host ""
        Read-Host "Press Enter to close" | Out-Null
    }
    exit 1
}

function Clean-UserPath([string]$Raw) {
    if (-not $Raw) { return "" }
    $p = $Raw.Trim().Trim('"').Trim("'").Trim()
    if (-not $p) { return "" }
    try { return [System.IO.Path]::GetFullPath($p) } catch { return $p }
}

function Read-JsonFile([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    try {
        $txt = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
        if (-not $txt.Trim()) { return $null }
        return ($txt | ConvertFrom-Json)
    } catch {
        return $null
    }
}

function Write-JsonFile([string]$Path, $Obj) {
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $json = $Obj | ConvertTo-Json -Depth 10
    [System.IO.File]::WriteAllText($Path, $json + "`n", $utf8NoBom)
}

function Resolve-IrodoriLayout([string]$Candidate) {
    if (-not $Candidate) { return $null }
    $dir = Clean-UserPath $Candidate
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $null }

    # Python executable candidates
    $pyCandidates = @(
        (Join-Path $dir ".venv\Scripts\python.exe"),
        (Join-Path $dir "venv\Scripts\python.exe"),
        (Join-Path $dir "Irodori-TTS-Server\.venv\Scripts\python.exe"),
        (Join-Path $dir "runtime\python.exe")
    )
    $py = $null
    foreach ($c in $pyCandidates) {
        if (Test-Path -LiteralPath $c -PathType Leaf) { $py = $c; break }
    }
    if (-not $py) { return $null }

    # Detect server source / package layout
    $serverSrcMerged = Join-Path $dir "Irodori-TTS-Server\src"
    $serverSrcLocal = Join-Path $dir "src"
    $corePkg = Join-Path $dir "irodori_tts"
    $hasMergedServer = Test-Path -LiteralPath (Join-Path $serverSrcMerged "irodori_openai_tts") -PathType Container
    $hasLocalServer = Test-Path -LiteralPath (Join-Path $serverSrcLocal "irodori_openai_tts") -PathType Container
    $hasCorePkg = Test-Path -LiteralPath $corePkg -PathType Container

    # Require at least one marker that this directory is Irodori-related
    $siteServer = Join-Path (Split-Path -Parent (Split-Path -Parent $py)) "Lib\site-packages\irodori_openai_tts"
    $hasInstalledServer = Test-Path -LiteralPath $siteServer -PathType Container
    if (-not ($hasMergedServer -or $hasLocalServer -or $hasInstalledServer -or $hasCorePkg)) {
        return $null
    }

    $pyPathParts = New-Object System.Collections.Generic.List[string]
    if ($hasMergedServer) { $pyPathParts.Add($serverSrcMerged) }
    if ($hasLocalServer) { $pyPathParts.Add($serverSrcLocal) }
    if ($hasCorePkg -or $hasMergedServer) { $pyPathParts.Add($dir) }

    return [PSCustomObject]@{
        RootDir    = $dir
        PythonExe  = $py
        PythonPath = ($pyPathParts -join ";")
    }
}

function Find-FirstFile([string[]]$Candidates) {
    foreach ($c in $Candidates) {
        if ($c -and (Test-Path -LiteralPath $c -PathType Leaf)) { return $c }
    }
    return ""
}

function Find-FirstDir([string[]]$Candidates) {
    foreach ($c in $Candidates) {
        if ($c -and (Test-Path -LiteralPath $c -PathType Container)) { return $c }
    }
    return ""
}

function Resolve-ModelPack([string]$Candidate, [string]$FallbackIrodoriDir) {
    if (-not $Candidate) { return $null }
    $dir = Clean-UserPath $Candidate
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $null }

    # 1) Locate model.safetensors (checkpoint)
    $ckpt = Find-FirstFile @(
        (Join-Path $dir "mashiro_v5_lora1500\model.safetensors"),
        (Join-Path $dir "models\mashiro_v5_lora1500\model.safetensors"),
        (Join-Path $dir "model.safetensors")
    )
    if (-not $ckpt) {
        # Scan immediate subfolders (and models\*) for any model.safetensors
        foreach ($scanRoot in @($dir, (Join-Path $dir "models"))) {
            if (Test-Path -LiteralPath $scanRoot -PathType Container) {
                $hit = Get-ChildItem -LiteralPath $scanRoot -Directory -ErrorAction SilentlyContinue |
                    ForEach-Object { Join-Path $_.FullName "model.safetensors" } |
                    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
                    Select-Object -First 1
                if ($hit) { $ckpt = $hit; break }
            }
        }
    }
    if (-not $ckpt) { return $null }

    $packRoot = $dir
    if ((Split-Path -Parent $ckpt) -eq $dir) {
        # User pointed directly at mashiro_v5_lora1500/
        $parent = Split-Path -Parent $dir
        if ($parent) { $packRoot = $parent }
    }

    # 2) Locate Semantic-DACVAE codec weights.pth (prefer inside model pack, fallback to Irodori dir)
    $codecCandidates = New-Object System.Collections.Generic.List[string]
    foreach ($base in @($dir, $packRoot, $FallbackIrodoriDir)) {
        if (-not $base) { continue }
        $codecCandidates.Add((Join-Path $base "Semantic-DACVAE-Japanese-32dim\weights.pth"))
        $codecCandidates.Add((Join-Path $base "models\Semantic-DACVAE-Japanese-32dim\weights.pth"))
    }
    $codec = Find-FirstFile $codecCandidates.ToArray()

    # 3) Locate voices/ dir (mashiro.wav / voices.json)
    $voicesCandidates = New-Object System.Collections.Generic.List[string]
    foreach ($base in @($dir, $packRoot, $FallbackIrodoriDir)) {
        if (-not $base) { continue }
        $vDir = Join-Path $base "voices"
        if ((Test-Path -LiteralPath (Join-Path $vDir "voices.json") -PathType Leaf) -or
            (Test-Path -LiteralPath (Join-Path $vDir "mashiro.wav") -PathType Leaf)) {
            $voicesCandidates.Add($vDir)
        }
    }
    $voicesDir = Find-FirstDir $voicesCandidates.ToArray()

    return [PSCustomObject]@{
        ModelDir   = $dir
        Checkpoint = $ckpt
        CodecPath  = $codec
        VoicesDir  = $voicesDir
    }
}

function Sync-MashiroConfig([string]$CfgPath, [string]$Endpoint) {
    if (-not (Test-Path -LiteralPath $CfgPath -PathType Leaf)) {
        return "skipped (config.json not found yet)"
    }
    try {
        $raw = [System.IO.File]::ReadAllText($CfgPath, [System.Text.Encoding]::UTF8)
        $cfg = $raw | ConvertFrom-Json
    } catch {
        return "skipped (failed to parse config.json)"
    }
    if ($null -eq $cfg) { return "skipped (empty config.json)" }

    $changed = $false
    if ($null -eq $cfg.PSObject.Properties["tts"]) {
        $cfg | Add-Member -MemberType NoteProperty -Name "tts" -Value ([PSCustomObject]@{})
        $changed = $true
    }
    $tts = $cfg.tts
    if ($null -eq $tts.PSObject.Properties["backend"]) {
        $tts | Add-Member -MemberType NoteProperty -Name "backend" -Value "irodori-v5"
        $changed = $true
    } elseif ([string]$tts.backend -ne "irodori-v5") {
        $tts.backend = "irodori-v5"
        $changed = $true
    }
    if ($null -eq $tts.PSObject.Properties["endpoint"]) {
        $tts | Add-Member -MemberType NoteProperty -Name "endpoint" -Value $Endpoint
        $changed = $true
    } elseif (-not [string]$tts.endpoint -or ([string]$tts.endpoint -match ":9880/?$" -or [string]$tts.endpoint -match ":9881/?$")) {
        $tts.endpoint = $Endpoint
        $changed = $true
    }

    if ($changed) {
        if (-not $DryRun) {
            Copy-Item -LiteralPath $CfgPath -Destination ($CfgPath + ".bak-irodori") -Force
            Write-JsonFile $CfgPath $cfg
        }
        return "updated (tts.backend=irodori-v5, tts.endpoint=$Endpoint)"
    }
    return "already aligned"
}

function Test-ServerAlive([string]$Url) {
    try {
        $resp = Invoke-WebRequest -Uri $Url -TimeoutSec 2 -UseBasicParsing -ErrorAction Stop
        if ($resp.StatusCode -eq 200) { return $true }
    } catch {}
    return $false
}

# ---- Load saved paths (unless -Reconfigure) ----------------------------------
$saved = $null
if (-not $Reconfigure) { $saved = Read-JsonFile $PathsFile }

# ---- Step 1: Resolve Irodori-TTS engine directory ----------------------------
$irodoriCandidates = New-Object System.Collections.Generic.List[string]
if ($IrodoriDir) { $irodoriCandidates.Add($IrodoriDir) }
if ($env:MASHIRO_IRODORI_DIR) { $irodoriCandidates.Add($env:MASHIRO_IRODORI_DIR) }
if ($saved -and $saved.irodori_dir) { $irodoriCandidates.Add([string]$saved.irodori_dir) }
foreach ($p in @(
    (Join-Path $Root "Irodori-TTS-5"),
    (Join-Path $Root "Irodori-TTS-Server"),
    (Join-Path $Root "Irodori-TTS"),
    (Join-Path $ParentRoot "Irodori-TTS-5"),
    (Join-Path $ParentRoot "Irodori-TTS-Server"),
    (Join-Path $ParentRoot "Irodori-TTS"),
    "D:\Irodori-TTS-5",
    "D:\Irodori-TTS-Server",
    "C:\Irodori-TTS-5",
    "C:\Irodori-TTS-Server"
)) {
    if ($p) { $irodoriCandidates.Add($p) }
}

$irodori = $null
foreach ($c in $irodoriCandidates) {
    $irodori = Resolve-IrodoriLayout $c
    if ($irodori) { break }
}

while (-not $irodori) {
    if ($NonInteractive) {
        Exit-Fail "Irodori-TTS engine directory not found. Pass -IrodoriDir or set MASHIRO_IRODORI_DIR."
    }
    Write-Host ""
    Write-Host "[1/2] Irodori-TTS engine not found automatically." -ForegroundColor Yellow
    Write-Host "      Expected a folder containing .venv\Scripts\python.exe and Irodori-TTS-Server."
    $inp = Read-Host "      Drag & drop your Irodori-TTS folder here and press Enter (or Q to quit)"
    if (-not $inp -or $inp.Trim().ToUpperInvariant() -eq "Q") { Exit-Fail "Cancelled by user." }
    $irodori = Resolve-IrodoriLayout $inp
    if (-not $irodori) {
        Write-Host "[!] Not a valid Irodori-TTS folder (missing .venv\Scripts\python.exe or server code)." -ForegroundColor Red
    }
}

# ---- Step 2: Resolve Mashiro v5 voice model pack -----------------------------
$modelCandidates = New-Object System.Collections.Generic.List[string]
if ($ModelDir) { $modelCandidates.Add($ModelDir) }
if ($env:MASHIRO_V5_MODEL_DIR) { $modelCandidates.Add($env:MASHIRO_V5_MODEL_DIR) }
if ($saved -and $saved.model_dir) { $modelCandidates.Add([string]$saved.model_dir) }
foreach ($p in @(
    (Join-Path $Root "resources\tts\irodori-v5"),
    (Join-Path $Root "resources\tts\mashiro_v5_lora1500"),
    (Join-Path $Root "resources\tts"),
    (Join-Path $Root "mashiro-irodori-v5"),
    (Join-Path $ParentRoot "mashiro-irodori-v5"),
    $irodori.RootDir,
    (Join-Path $irodori.RootDir "models")
)) {
    if ($p) { $modelCandidates.Add($p) }
}

$modelPack = $null
foreach ($c in $modelCandidates) {
    $modelPack = Resolve-ModelPack $c $irodori.RootDir
    if ($modelPack) { break }
}

while (-not $modelPack) {
    if ($NonInteractive) {
        Exit-Fail "Mashiro v5 voice model pack not found (model.safetensors). Pass -ModelDir or extract into resources\tts\irodori-v5\."
    }
    Write-Host ""
    Write-Host "[2/2] Mashiro v5 voice model pack not found automatically." -ForegroundColor Yellow
    Write-Host "      Extract the Release split-volume archive into resources\tts\irodori-v5\,"
    Write-Host "      or drag & drop the extracted folder here (must contain model.safetensors)."
    $inp = Read-Host "      Drag & drop your Mashiro v5 model folder here and press Enter (or Q to quit)"
    if (-not $inp -or $inp.Trim().ToUpperInvariant() -eq "Q") { Exit-Fail "Cancelled by user." }
    $modelPack = Resolve-ModelPack $inp $irodori.RootDir
    if (-not $modelPack) {
        Write-Host "[!] model.safetensors not found under that folder." -ForegroundColor Red
    }
}

# ---- Step 3: Save resolved paths & sync config.json --------------------------
$endpoint = "http://${BindHost}:${Port}"
if (-not $DryRun) {
    Write-JsonFile $PathsFile ([PSCustomObject]@{
        irodori_dir = $irodori.RootDir
        model_dir   = $modelPack.ModelDir
        host        = $BindHost
        port        = $Port
        precision   = $Precision
        device      = $Device
    })
}

$configSyncNote = "skipped (-SkipConfigSync)"
if (-not $SkipConfigSync) {
    $configSyncNote = Sync-MashiroConfig $ConfigPath $endpoint
}

# ---- Summary output ----------------------------------------------------------
Write-Host "============================================================"
Write-Host " MashiroPet - Irodori-TTS v5 Voice Service"
Write-Host "============================================================"
Write-Host " Irodori Dir : $($irodori.RootDir)"
Write-Host " Python      : $($irodori.PythonExe)"
Write-Host " Checkpoint  : $($modelPack.Checkpoint)"
Write-Host " Codec       : $(if ($modelPack.CodecPath) { $modelPack.CodecPath } else { '(not found locally - server may download)' })"
Write-Host " Voices Dir  : $(if ($modelPack.VoicesDir) { $modelPack.VoicesDir } else { '(not found - voice ref required)' })"
Write-Host " Endpoint    : $endpoint (precision=$Precision, device=$Device)"
Write-Host " config.json : $configSyncNote"
Write-Host "============================================================"

if ($DryRun) {
    Write-Host "[DRY-RUN] OK - resolved all paths without starting uvicorn."
    exit 0
}

# ---- Step 4: Guard against duplicate server ----------------------------------
if (Test-ServerAlive "$endpoint/health") {
    Write-Host "[OK] Irodori-TTS v5 is already running on $endpoint -- nothing to start." -ForegroundColor Green
    if (-not $NoPause -and -not $NonInteractive) { Start-Sleep -Seconds 3 }
    exit 0
}

# ---- Step 5: Environment variables & import check ----------------------------
Set-Location $irodori.RootDir
[Environment]::CurrentDirectory = $irodori.RootDir

$env:PYTHONIOENCODING        = "utf-8"
if ($irodori.PythonPath) { $env:PYTHONPATH = $irodori.PythonPath }
$env:IRODORI_CHECKPOINT      = $modelPack.Checkpoint
if ($modelPack.CodecPath) { $env:IRODORI_CODEC_REPO = $modelPack.CodecPath }
$env:IRODORI_MODEL_PRECISION = $Precision
$env:IRODORI_CODEC_PRECISION = $Precision
$env:IRODORI_MODEL_DEVICE    = $Device
$env:IRODORI_CODEC_DEVICE    = $Device
if ($modelPack.VoicesDir) { $env:IRODORI_VOICES_DIR = $modelPack.VoicesDir }
$env:IRODORI_DEFAULT_VOICE   = "mashiro"
$env:IRODORI_PRELOAD         = "true"

& $irodori.PythonExe -c "import irodori_openai_tts" 2>$null
if ($LASTEXITCODE -ne 0) {
    Exit-Fail "Python in $($irodori.RootDir) cannot import 'irodori_openai_tts'. Install Irodori-TTS-Server dependencies (uv sync / pip install -e .) and retry."
}

Write-Host "[i] Starting Irodori-TTS v5 on $endpoint (first load takes ~30-70s)..."
Write-Host "[i] Keep this window open while using voice; press Ctrl+C to stop."
& $irodori.PythonExe -u -m irodori_openai_tts --host $BindHost --port $Port
$rc = $LASTEXITCODE
Write-Host ""
Write-Host "[tts] Irodori-TTS v5 exited with code $rc"
if (-not $NoPause -and -not $NonInteractive) {
    Read-Host "Press Enter to close" | Out-Null
}
exit $rc
