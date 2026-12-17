#requires -Version 5.1
<#
.SYNOPSIS
  Auto-pair, diagnose, and optionally one-click deploy the local Irodori-TTS v5
  OpenAI-compatible server (127.0.0.1:8088) for MashiroPet.

.DESCRIPTION
  NOTE: Keep this file 100% ASCII on disk (Windows PowerShell 5.1 parses BOM-less UTF-8 as ANSI).
  Chinese prompts are emitted at runtime via [regex]::Unescape("\uXXXX...") through WriteConsoleW.

  Capabilities:
    1) Precise diagnosis of wrong folders (e.g. legacy Aratako/Irodori-TTS Release v4 source zip,
       source folder without .venv, Irodori TTS Desktop, or Mashiro model pack dragged into step 1).
    2) One-click automatic deployment of Aratako/Irodori-TTS-Server (v5 + CUDA cu128 / CPU):
       - Bootstraps portable uv.exe from Tsinghua Tuna / Aliyun PyPI mirror (no Python required);
       - Bootstraps portable MinGit from NPMMirror if git.exe is missing (no Git install required);
       - Auto-detects local proxy (system proxy / 7890 / 7897 / 10808 / 10809) or uses GitHub mirrors
         for the ~15 MB repo clone while keeping 2.8 GB PyTorch CUDA & PyPI downloads on mainland China
         mirrors (Nanjing University + Tsinghua Tuna) with automatic fallback to official indexes.
    3) Auto-discovers (or extracts .7z.001 via 7-Zip) the Mashiro v5 unified voice model pack,
       remembers paths in irodori-v5-paths.json, aligns config.json, and starts 127.0.0.1:8088.
#>
param(
    [string]$Root = "",
    [string]$IrodoriDir = "",
    [string]$ModelDir = "",
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8088,
    [string]$Precision = "",
    [string]$Device = "",
    [string]$Proxy = "",
    [ValidateSet("auto", "cn", "official")]
    [string]$MirrorMode = "auto",
    [switch]$AutoInstall,
    [string]$InstallDir = "",
    [string]$DiagnosePath = "",
    [switch]$Reconfigure,
    [switch]$DryRun,
    [switch]$NonInteractive,
    [switch]$SkipConfigSync,
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"

function U([string]$Escaped) {
    return [regex]::Unescape($Escaped)
}

if (-not $Root) { $Root = Split-Path -Parent $PSCommandPath }
$Root = [System.IO.Path]::GetFullPath($Root)
$ParentRoot = Split-Path -Parent $Root
$PathsFile = Join-Path $Root "irodori-v5-paths.json"
$ConfigPath = Join-Path $Root "config.json"
$ToolsDir = Join-Path $Root "_data\tools"
$script:RememberedModelFromStep1 = ""

function Exit-Fail([string]$Message) {
    Write-Host "[X] $Message" -ForegroundColor Red
    if (-not $NoPause -and -not $NonInteractive) {
        Write-Host ""
        Read-Host (U "\u6309\u56de\u8f66\u952e\u5173\u95ed\u7a97\u53e3 (Press Enter to close)") | Out-Null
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
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    $json = $Obj | ConvertTo-Json -Depth 10
    [System.IO.File]::WriteAllText($Path, $json + "`n", $utf8NoBom)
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

function Test-HasV5CoreMarkers([string]$CorePkgDir) {
    if (-not (Test-Path -LiteralPath $CorePkgDir -PathType Container)) { return $false }
    try {
        $pyFiles = Get-ChildItem -LiteralPath $CorePkgDir -Filter "*.py" -Recurse -ErrorAction SilentlyContinue
        foreach ($f in $pyFiles) {
            $content = [System.IO.File]::ReadAllText($f.FullName, [System.Text.Encoding]::UTF8)
            if ($content.Contains("SCOPED_ANNOTATION_TAGS")) { return $true }
        }
    } catch {}
    return $false
}

function Resolve-IrodoriLayout([string]$Candidate) {
    if (-not $Candidate) { return $null }
    $dir = Clean-UserPath $Candidate
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $null }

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

    $serverSrcMerged = Join-Path $dir "Irodori-TTS-Server\src"
    $serverSrcLocal = Join-Path $dir "src"
    $corePkg = Join-Path $dir "irodori_tts"
    $hasMergedServer = Test-Path -LiteralPath (Join-Path $serverSrcMerged "irodori_openai_tts") -PathType Container
    $hasLocalServer = Test-Path -LiteralPath (Join-Path $serverSrcLocal "irodori_openai_tts") -PathType Container
    $hasCorePkg = Test-Path -LiteralPath $corePkg -PathType Container

    # Reject legacy v4 directory even if it has a .venv!
    if ($hasCorePkg -and -not $hasMergedServer -and -not $hasLocalServer) {
        if (-not (Test-HasV5CoreMarkers $corePkg)) { return $null }
    }

    $venvRoot = Split-Path -Parent (Split-Path -Parent $py)
    $siteServer = Join-Path $venvRoot "Lib\site-packages\irodori_openai_tts"
    $hasInstalledServer = Test-Path -LiteralPath $siteServer -PathType Container

    # Must actually contain Irodori-TTS-Server (merged, local src, or installed in site-packages)
    if (-not ($hasMergedServer -or $hasLocalServer -or $hasInstalledServer)) {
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

function Diagnose-IrodoriCandidate([string]$Candidate) {
    $dir = Clean-UserPath $Candidate
    if (-not $dir -or -not (Test-Path -LiteralPath $dir -PathType Container)) {
        return [PSCustomObject]@{
            Kind = "missing_dir"
            CanSyncInPlace = $false
            IsModelPack = $false
            Message = (U "\u76ee\u5f55\u4e0d\u5b58\u5728\u6216\u4e0d\u662f\u6587\u4ef6\u5939\uff0c\u8bf7\u786e\u8ba4\u62d6\u5165\u7684\u662f\u89e3\u538b\u540e\u7684\u6587\u4ef6\u5939\u8def\u5f84\u3002")
        }
    }

    # Case 1: User dragged Mashiro v5 model pack into Step 1
    $maybeModel = Resolve-ModelPack $dir ""
    $hasAnyServer = (Test-Path -LiteralPath (Join-Path $dir "src\irodori_openai_tts") -PathType Container) -or
                    (Test-Path -LiteralPath (Join-Path $dir "Irodori-TTS-Server\src\irodori_openai_tts") -PathType Container)
    $hasCorePkg = Test-Path -LiteralPath (Join-Path $dir "irodori_tts") -PathType Container
    if ($maybeModel -and -not $hasAnyServer -and -not $hasCorePkg) {
        return [PSCustomObject]@{
            Kind = "model_pack"
            CanSyncInPlace = $false
            IsModelPack = $true
            Message = (U "\u4f60\u62d6\u5165\u7684\u662f\u300c\u771f\u767d v5 \u8bed\u97f3\u6a21\u578b\u5305\u300d\uff08\u5df2\u81ea\u52a8\u5e2e\u4f60\u8bb0\u4f4f\u8be5\u6a21\u578b\u8def\u5f84\uff01\uff09\uff1b\u7b2c 1 \u6b65\u9700\u8981\u7684\u662f\u8bed\u97f3\u670d\u52a1\u7aef Irodori-TTS-Server\uff0c\u76f4\u63a5\u6309\u56de\u8f66\u5373\u53ef\u4e00\u952e\u81ea\u52a8\u4e0b\u8f7d\u90e8\u7f72\u670d\u52a1\u7aef\u3002")
        }
    }

    # Case 2: User dragged Irodori TTS Desktop
    if (Test-Path -LiteralPath (Join-Path $dir "Irodori-TTS-Desktop.exe") -PathType Leaf) {
        return [PSCustomObject]@{
            Kind = "desktop_app"
            CanSyncInPlace = $false
            IsModelPack = $false
            Message = (U "\u68c0\u6d4b\u5230 Irodori TTS Desktop \u684c\u9762\u5ba2\u6237\u7aef\u76ee\u5f55\uff1a\u5b83\u4e0d\u542b\u684c\u5ba0\u6240\u9700\u7684 8088 \u63a5\u53e3\u670d\u52a1\u7aef\u3002v5 \u6a21\u578b\u9700\u8981 Irodori-TTS-Server\uff0c\u8bf7\u76f4\u63a5\u9009\u62e9\u4e00\u952e\u81ea\u52a8\u4e0b\u8f7d\u5b89\u88c5\u3002")
        }
    }

    # Case 3: User downloaded Aratako/Irodori-TTS Release v4 (or legacy v4 folder)
    $hasV4VoiceDesign = Test-Path -LiteralPath (Join-Path $dir "gradio_app_voicedesign.py") -PathType Leaf
    if ($hasCorePkg) {
        $isV5Core = Test-HasV5CoreMarkers (Join-Path $dir "irodori_tts")
        if ($hasV4VoiceDesign -or (-not $isV5Core)) {
            return [PSCustomObject]@{
                Kind = "legacy_v4"
                CanSyncInPlace = $false
                IsModelPack = $false
                Message = (U "\u68c0\u6d4b\u5230\u65e7\u7248 v4 / \u672a\u5b89\u88c5\u865a\u62df\u73af\u5883\uff0cv5 \u6a21\u578b\u9700\u8981 Irodori-TTS-Server\uff01\uff08\u8bf4\u660e\uff1aAratako/Irodori-TTS \u7684 Release v4 \u662f\u65e7\u67b6\u6784\u6e90\u7801\u5f52\u6863\uff0c\u65e0\u6cd5\u52a0\u8f7d\u771f\u767d v5 \u6a21\u578b\uff0c\u4e5f\u4e0d\u542b 8088 \u670d\u52a1\u7aef\u4e0e .venv\uff1b\u8bf7\u52ff\u4f7f\u7528\u8be5\u76ee\u5f55\uff0c\u76f4\u63a5\u9009\u4e00\u952e\u81ea\u52a8\u5b89\u88c5\u5373\u53ef\uff09\u3002")
            }
        }
    }

    # Case 4: User has Irodori-TTS-Server source folder, but hasn't run uv sync (.venv missing)
    $serverRoot = ""
    if (Test-Path -LiteralPath (Join-Path $dir "src\irodori_openai_tts") -PathType Container) {
        $serverRoot = $dir
    } elseif (Test-Path -LiteralPath (Join-Path $dir "Irodori-TTS-Server\src\irodori_openai_tts") -PathType Container) {
        $serverRoot = Join-Path $dir "Irodori-TTS-Server"
    }
    if ($serverRoot) {
        return [PSCustomObject]@{
            Kind = "server_no_venv"
            CanSyncInPlace = $true
            ServerRoot = $serverRoot
            IsModelPack = $false
            Message = (U "\u68c0\u6d4b\u5230\u65e7\u7248 v4 / \u672a\u5b89\u88c5\u865a\u62df\u73af\u5883\uff0cv5 \u6a21\u578b\u9700\u8981 Irodori-TTS-Server \u7684 .venv \u8fd0\u884c\u73af\u5883\uff01\uff08\u5f53\u524d\u76ee\u5f55\u5df2\u6709 Irodori-TTS-Server \u6e90\u7801\uff0c\u4f46\u7f3a\u5c11 .venv\\Scripts\\python.exe\uff0c\u53ef\u4e00\u952e\u81ea\u52a8\u8865\u88c5\u865a\u62df\u73af\u5883\uff09\u3002")
        }
    }

    # Case 5: User has Irodori-TTS v5 main repo source zip without Irodori-TTS-Server
    if ($hasCorePkg) {
        return [PSCustomObject]@{
            Kind = "v5_core_no_server"
            CanSyncInPlace = $false
            IsModelPack = $false
            Message = (U "\u68c0\u6d4b\u5230\u65e7\u7248 v4 / \u672a\u5b89\u88c5\u865a\u62df\u73af\u5883\uff0cv5 \u6a21\u578b\u9700\u8981 Irodori-TTS-Server\uff01\uff08\u5f53\u524d\u76ee\u5f55\u53ea\u6709 Irodori-TTS \u672c\u4f53\u6e90\u7801\uff0c\u7f3a\u5c11 8088 HTTP \u670d\u52a1\u7aef Irodori-TTS-Server \u4e0e .venv \u73af\u5883\uff0c\u8bf7\u76f4\u63a5\u9009\u4e00\u952e\u81ea\u52a8\u5b89\u88c5\uff09\u3002")
        }
    }

    return [PSCustomObject]@{
        Kind = "invalid"
        CanSyncInPlace = $false
        IsModelPack = $false
        Message = (U "\u68c0\u6d4b\u5230\u65e7\u7248 v4 / \u672a\u5b89\u88c5\u865a\u62df\u73af\u5883\uff0cv5 \u6a21\u578b\u9700\u8981 Irodori-TTS-Server\uff01\uff08\u8be5\u76ee\u5f55\u4e0b\u672a\u627e\u5230 .venv\\Scripts\\python.exe \u6216 irodori_openai_tts \u670d\u52a1\u7aef\u4ee3\u7801\uff09\u3002")
    }
}

function Resolve-ModelPack([string]$Candidate, [string]$FallbackIrodoriDir) {
    if (-not $Candidate) { return $null }
    $dir = Clean-UserPath $Candidate
    if (-not (Test-Path -LiteralPath $dir -PathType Container)) { return $null }

    $ckpt = Find-FirstFile @(
        (Join-Path $dir "mashiro_v5_lora1500\model.safetensors"),
        (Join-Path $dir "models\mashiro_v5_lora1500\model.safetensors"),
        (Join-Path $dir "model.safetensors")
    )
    if (-not $ckpt) {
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
        $parent = Split-Path -Parent $dir
        if ($parent) { $packRoot = $parent }
    }

    $codecCandidates = New-Object System.Collections.Generic.List[string]
    foreach ($base in @($dir, $packRoot, $FallbackIrodoriDir)) {
        if (-not $base) { continue }
        $codecCandidates.Add((Join-Path $base "Semantic-DACVAE-Japanese-32dim\weights.pth"))
        $codecCandidates.Add((Join-Path $base "models\Semantic-DACVAE-Japanese-32dim\weights.pth"))
    }
    $codec = Find-FirstFile $codecCandidates.ToArray()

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

# ---- Optional: standalone diagnosis mode (for tests & setup wizard) ----------
if ($DiagnosePath) {
    $okLayout = Resolve-IrodoriLayout $DiagnosePath
    if ($okLayout) {
        Write-Host "DIAG_KIND=valid"
        Write-Host "DIAG_PYTHON=$($okLayout.PythonExe)"
        exit 0
    }
    $diag = Diagnose-IrodoriCandidate $DiagnosePath
    Write-Host "DIAG_KIND=$($diag.Kind)"
    Write-Host "[!] $($diag.Message)"
    exit 2
}

# ---- Hardware & Network Helpers for One-Click Auto-Deploy --------------------
function Test-NvidiaGpu {
    $smi = Find-FirstFile @(
        (Join-Path $env:SystemRoot "System32\nvidia-smi.exe"),
        "C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"
    )
    if (-not $smi) {
        $cmd = Get-Command "nvidia-smi.exe" -ErrorAction SilentlyContinue
        if ($cmd) { $smi = $cmd.Source }
    }
    if (-not $smi) { return $false }
    try {
        & $smi -L >$null 2>&1
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Test-LocalPortOpen([int]$TestPort) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect("127.0.0.1", $TestPort, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(180, $false)
        if ($ok -and $client.Connected) {
            $client.Close()
            return $true
        }
        $client.Close()
    } catch {}
    return $false
}

function Detect-LocalProxy {
    if ($Proxy) { return $Proxy.Trim() }
    foreach ($ev in @($env:HTTPS_PROXY, $env:HTTP_PROXY, $env:ALL_PROXY)) {
        if ($ev -and $ev.Trim()) { return $ev.Trim() }
    }
    try {
        $reg = Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings" -ErrorAction SilentlyContinue
        if ($reg -and $reg.ProxyEnable -eq 1 -and $reg.ProxyServer) {
            $ps = [string]$reg.ProxyServer
            if ($ps -match "https=([^;]+)") {
                $val = $Matches[1]
            } elseif ($ps -match "http=([^;]+)") {
                $val = $Matches[1]
            } else {
                $val = ($ps -split ";")[0]
            }
            if ($val -and $val -notmatch "^https?://") { $val = "http://$val" }
            if ($val) { return $val }
        }
    } catch {}
    foreach ($portCandidate in @(7890, 7897, 10809, 10808)) {
        if (Test-LocalPortOpen $portCandidate) {
            return "http://127.0.0.1:$portCandidate"
        }
    }
    return ""
}

function Invoke-CurlDownload([string]$Url, [string]$DestFile, [string]$UseProxy = "") {
    $curlExe = Join-Path $env:SystemRoot "System32\curl.exe"
    $parent = Split-Path -Parent $DestFile
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    if (Test-Path -LiteralPath $curlExe) {
        $argsList = @("-fL", "--retry", "3", "--retry-delay", "2", "--connect-timeout", "15", "-o", $DestFile)
        if ($UseProxy) { $argsList += @("-x", $UseProxy) }
        $argsList += $Url
        & $curlExe @argsList
        return ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $DestFile) -and (Get-Item -LiteralPath $DestFile).Length -gt 0)
    }
    try {
        if ($UseProxy) {
            Invoke-WebRequest -Uri $Url -OutFile $DestFile -Proxy $UseProxy -UseBasicParsing -TimeoutSec 120
        } else {
            Invoke-WebRequest -Uri $Url -OutFile $DestFile -UseBasicParsing -TimeoutSec 120
        }
        return ((Test-Path -LiteralPath $DestFile) -and (Get-Item -LiteralPath $DestFile).Length -gt 0)
    } catch {
        return $false
    }
}

function Invoke-CurlText([string]$Url, [string]$UseProxy = "") {
    $curlExe = Join-Path $env:SystemRoot "System32\curl.exe"
    if (Test-Path -LiteralPath $curlExe) {
        $argsList = @("-fsSL", "--connect-timeout", "10", "--max-time", "25")
        if ($UseProxy) { $argsList += @("-x", $UseProxy) }
        $argsList += $Url
        $out = & $curlExe @argsList 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return ($out -join "`n") }
        return ""
    }
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 20
        return [string]$resp.Content
    } catch {
        return ""
    }
}

function Ensure-PortableUv([string]$UseProxy = "") {
    $cmd = Get-Command "uv.exe" -ErrorAction SilentlyContinue
    if ($cmd -and (Test-Path -LiteralPath $cmd.Source)) { return $cmd.Source }
    $userUv = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
    if (Test-Path -LiteralPath $userUv) { return $userUv }
    $localUv = Join-Path $ToolsDir "uv\uv.exe"
    if (Test-Path -LiteralPath $localUv) { return $localUv }

    Write-Host (U "[*] \u6b63\u5728\u4ece\u56fd\u5185\u955c\u50cf\u4e0b\u8f7d\u4fbf\u643a\u7248\u5305\u7ba1\u7406\u5668 uv.exe\uff08\u514d\u88c5 Python\uff09...") -ForegroundColor Cyan
    $indexes = @(
        "https://pypi.tuna.tsinghua.edu.cn/simple/uv/",
        "https://mirrors.aliyun.com/pypi/simple/uv/",
        "https://pypi.org/simple/uv/"
    )
    $whlUrl = ""
    foreach ($idxUrl in $indexes) {
        $p = if ($idxUrl -match "pypi\.org") { $UseProxy } else { "" }
        $html = Invoke-CurlText $idxUrl $p
        if (-not $html) { continue }
        $ms = [regex]::Matches($html, 'href="([^"]+win_amd64\.whl[^"]*)"')
        if ($ms.Count -gt 0) {
            $rawHref = $ms[$ms.Count - 1].Groups[1].Value
            $cleanHref = ($rawHref -split "#")[0]
            $baseUri = [System.Uri]$idxUrl
            $whlUrl = ([System.Uri]::new($baseUri, $cleanHref)).AbsoluteUri
            break
        }
    }
    if (-not $whlUrl) {
        throw (U "\u65e0\u6cd5\u4ece\u6e05\u534e/\u963f\u91cc/\u5b98\u65b9\u955c\u50cf\u83b7\u53d6 uv \u4e0b\u8f7d\u5730\u5740\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u8fde\u63a5\u3002")
    }

    $tmpZip = Join-Path $ToolsDir "uv\uv_pkg.zip"
    $dlProxy = if ($whlUrl -match "pypi\.org|files\.pythonhosted\.org") { $UseProxy } else { "" }
    if (-not (Invoke-CurlDownload $whlUrl $tmpZip $dlProxy)) {
        throw (U "\u4e0b\u8f7d uv.exe \u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u6216\u4ee3\u7406\u8bbe\u7f6e\u3002")
    }

    $extractDir = Join-Path $ToolsDir "uv\_extract"
    if (Test-Path -LiteralPath $extractDir) { Remove-Item -LiteralPath $extractDir -Recurse -Force }
    Expand-Archive -LiteralPath $tmpZip -DestinationPath $extractDir -Force
    $foundUv = Get-ChildItem -LiteralPath $extractDir -Filter "uv.exe" -Recurse | Select-Object -First 1
    if (-not $foundUv) { throw "uv.exe missing inside wheel archive." }
    Copy-Item -LiteralPath $foundUv.FullName -Destination $localUv -Force
    $foundUvx = Get-ChildItem -LiteralPath $extractDir -Filter "uvx.exe" -Recurse | Select-Object -First 1
    if ($foundUvx) { Copy-Item -LiteralPath $foundUvx.FullName -Destination (Join-Path $ToolsDir "uv\uvx.exe") -Force }
    Remove-Item -LiteralPath $extractDir, $tmpZip -Recurse -Force -ErrorAction SilentlyContinue
    Write-Host (U "[OK] \u4fbf\u643a\u7248 uv.exe \u5df2\u5c31\u7eea\u3002") -ForegroundColor Green
    return $localUv
}

function Ensure-PortableGit([string]$UseProxy = "") {
    $cmd = Get-Command "git.exe" -ErrorAction SilentlyContinue
    if ($cmd -and (Test-Path -LiteralPath $cmd.Source)) { return $cmd.Source }
    $localGit = Join-Path $ToolsDir "mingit\cmd\git.exe"
    if (Test-Path -LiteralPath $localGit) {
        $env:PATH = "$(Join-Path $ToolsDir 'mingit\cmd');$env:PATH"
        return $localGit
    }

    Write-Host (U "[*] \u672a\u68c0\u6d4b\u5230\u7cfb\u7edf Git\uff0c\u6b63\u5728\u4ece\u56fd\u5185\u955c\u50cf\u4e0b\u8f7d\u4fbf\u643a\u7248 MinGit\uff08\u514d\u5b89\u88c5\uff09...") -ForegroundColor Cyan
    $zipUrl = ""
    $listJson = Invoke-CurlText "https://registry.npmmirror.com/-/binary/git-for-windows/" ""
    if ($listJson) {
        try {
            $dirs = $listJson | ConvertFrom-Json
            $verList = @($dirs | Where-Object { $_.name -match '^v2\.\d+\.\d+\.windows\.\d+/$' })
            for ($i = $verList.Count - 1; $i -ge 0 -and $i -ge ($verList.Count - 5); $i--) {
                $subTxt = Invoke-CurlText $verList[$i].url ""
                if (-not $subTxt) { continue }
                $subItems = $subTxt | ConvertFrom-Json
                $mg = $subItems | Where-Object { $_.name -match '^MinGit-.*-64-bit\.zip$' -and $_.name -notmatch 'busybox' } | Select-Object -First 1
                if ($mg -and $mg.url) { $zipUrl = [string]$mg.url; break }
            }
        } catch {}
    }
    if (-not $zipUrl) {
        throw (U "\u65e0\u6cd5\u4ece\u56fd\u5185\u955c\u50cf\u83b7\u53d6\u4fbf\u643a\u7248 MinGit\uff0c\u8bf7\u5148\u5b89\u88c5 Git (https://git-scm.com/download/win) \u6216\u68c0\u67e5\u7f51\u7edc\u3002")
    }

    $tmpGitZip = Join-Path $ToolsDir "mingit_pkg.zip"
    if (-not (Invoke-CurlDownload $zipUrl $tmpGitZip "")) {
        throw (U "\u4e0b\u8f7d\u4fbf\u643a\u7248 MinGit \u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u8fde\u63a5\u3002")
    }
    $mingitDir = Join-Path $ToolsDir "mingit"
    if (Test-Path -LiteralPath $mingitDir) { Remove-Item -LiteralPath $mingitDir -Recurse -Force }
    New-Item -ItemType Directory -Path $mingitDir -Force | Out-Null
    Expand-Archive -LiteralPath $tmpGitZip -DestinationPath $mingitDir -Force
    Remove-Item -LiteralPath $tmpGitZip -Force -ErrorAction SilentlyContinue
    if (-not (Test-Path -LiteralPath $localGit)) {
        throw "MinGit extracted but cmd\git.exe not found."
    }
    $env:PATH = "$(Join-Path $mingitDir 'cmd');$env:PATH"
    Write-Host (U "[OK] \u4fbf\u643a\u7248 MinGit \u5df2\u5c31\u7eea\u3002") -ForegroundColor Green
    return $localGit
}

function Set-EphemeralGitTransport([string]$SelectedProxy, [string]$GhMirrorPrefix) {
    # Uses process-scoped environment variables ONLY; never modifies user's ~/.gitconfig
    Remove-Item Env:\GIT_CONFIG_COUNT -ErrorAction SilentlyContinue
    Remove-Item Env:\GIT_CONFIG_KEY_0 -ErrorAction SilentlyContinue
    Remove-Item Env:\GIT_CONFIG_VALUE_0 -ErrorAction SilentlyContinue
    Remove-Item Env:\GIT_CONFIG_KEY_1 -ErrorAction SilentlyContinue
    Remove-Item Env:\GIT_CONFIG_VALUE_1 -ErrorAction SilentlyContinue

    if ($SelectedProxy) {
        $env:HTTP_PROXY = $SelectedProxy
        $env:HTTPS_PROXY = $SelectedProxy
        $env:GIT_CONFIG_COUNT = "2"
        $env:GIT_CONFIG_KEY_0 = "http.proxy"
        $env:GIT_CONFIG_VALUE_0 = $SelectedProxy
        $env:GIT_CONFIG_KEY_1 = "https.proxy"
        $env:GIT_CONFIG_VALUE_1 = $SelectedProxy
    } elseif ($GhMirrorPrefix) {
        $env:GIT_CONFIG_COUNT = "1"
        $env:GIT_CONFIG_KEY_0 = "url.${GhMirrorPrefix}https://github.com/.insteadOf"
        $env:GIT_CONFIG_VALUE_0 = "https://github.com/"
    }
}

function Install-IrodoriServer([string]$ExistingServerRoot = "") {
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host (U " \u4e00\u952e\u90e8\u7f72\u5b98\u65b9 Irodori-TTS-Server (v5 \u8bed\u97f3\u670d\u52a1\u7aef)") -ForegroundColor Cyan
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host (U "\u3010\u56fd\u5185\u7f51\u7edc\u4e0e\u4ee3\u7406\u8bf4\u660e\u3011") -ForegroundColor Yellow
    Write-Host (U "  1. \u65e0\u9700\u4f60\u9884\u5148\u5b89\u88c5 Python \u6216 Git\uff08\u811a\u672c\u81ea\u52a8\u51c6\u5907\u4fbf\u643a\u7248 uv \u4e0e MinGit\uff09\u3002")
    Write-Host (U "  2. PyTorch (\u7ea6 2.8GB) \u4e0e\u5e38\u89c4\u4f9d\u8d56\u4f18\u5148\u8d70\u56fd\u5185\u955c\u50cf\uff08\u5357\u4eac\u5927\u5b66 / \u6e05\u534e Tuna\uff09\uff0c\u9ad8\u901f\u4e14\u4e0d\u8017\u4ee3\u7406\u6d41\u91cf\u3002")
    Write-Host (U "  3. \u62c9\u53d6 GitHub \u4ed3\u5e93\u6e90\u7801\uff08\u7ea6 15MB\uff09\u5728\u4e2d\u56fd\u5927\u9646\u7f51\u7edc\u4e0b\u5efa\u8bae\u5f00\u542f\u672c\u673a\u4ee3\u7406\uff08Clash/v2ray \u7b49\uff09\uff0c")
    Write-Host (U "     \u82e5\u65e0\u4ee3\u7406\uff0c\u811a\u672c\u4e5f\u4f1a\u81ea\u52a8\u5c1d\u8bd5 GitHub \u56fd\u5185\u52a0\u901f\u955c\u50cf\uff0c\u5931\u8d25\u65f6\u53ef\u914d\u7f6e\u4ee3\u7406\u540e\u91cd\u8dd1\uff08\u652f\u6301\u65ad\u70b9\u7eed\u88c5\uff09\u3002")
    Write-Host ""

    $targetDir = $ExistingServerRoot
    if (-not $targetDir) {
        $defaultInstallDir = if ($InstallDir) { Clean-UserPath $InstallDir } else { Join-Path $ParentRoot "Irodori-TTS-Server" }
        if ($NonInteractive) {
            $targetDir = $defaultInstallDir
        } else {
            Write-Host ((U "\u9ed8\u8ba4\u5b89\u88c5\u8def\u5f84\uff1a") + $defaultInstallDir)
            $customDir = Read-Host (U "\u76f4\u63a5\u6309\u56de\u8f66\u4f7f\u7528\u9ed8\u8ba4\u8def\u5f84\uff0c\u6216\u8f93\u5165/\u62d6\u5165\u4f60\u60f3\u5b89\u88c5\u7684\u76ee\u5f55")
            $targetDir = if ($customDir -and $customDir.Trim()) { Clean-UserPath $customDir } else { $defaultInstallDir }
        }
    }

    # Network / Proxy choice
    $detectedProxy = Detect-LocalProxy
    $chosenProxy = ""
    $useCnMirrors = ($MirrorMode -ne "official")

    if ($MirrorMode -eq "official") {
        $chosenProxy = $detectedProxy
        $useCnMirrors = $false
    } elseif ($NonInteractive) {
        $chosenProxy = $detectedProxy
    } else {
        if ($detectedProxy) {
            Write-Host ((U "\u5df2\u81ea\u52a8\u68c0\u6d4b\u5230\u672c\u673a\u4ee3\u7406\uff1a") + $detectedProxy) -ForegroundColor Green
            $pInp = Read-Host (U "\u76f4\u63a5\u6309\u56de\u8f66\u4f7f\u7528\u300c\u672c\u673a\u4ee3\u7406\u62c9\u53d6 GitHub + \u56fd\u5185\u955c\u50cf\u4e0b PyTorch\u300d(\u63a8\u8350)\uff1b\u8f93\u5165 M \u6539\u7528\u65e0\u4ee3\u7406\u7eaf\u56fd\u5185\u955c\u50cf\uff1b\u6216\u8f93\u5165\u5176\u5b83\u4ee3\u7406\u5730\u5740")
            $t = if ($pInp) { $pInp.Trim() } else { "" }
            if (-not $t) {
                $chosenProxy = $detectedProxy
            } elseif ($t.ToUpperInvariant() -eq "M") {
                $chosenProxy = ""
                $useCnMirrors = $true
            } else {
                $chosenProxy = $t
            }
        } else {
            Write-Host (U "\u672a\u81ea\u52a8\u68c0\u6d4b\u5230\u672c\u673a\u4ee3\u7406\u3002") -ForegroundColor Yellow
            $pInp = Read-Host (U "\u76f4\u63a5\u6309\u56de\u8f66\u4f7f\u7528\u300c\u7eaf\u56fd\u5185\u955c\u50cf\u52a0\u901f\u6a21\u5f0f\u300d\uff1b\u82e5\u4f60\u5f00\u542f\u4e86\u4ee3\u7406\u8bf7\u76f4\u63a5\u8f93\u5165\u5730\u5740\uff08\u5982 http://127.0.0.1:7890\uff09")
            $t = if ($pInp) { $pInp.Trim() } else { "" }
            if ($t) { $chosenProxy = $t }
        }
    }

    # Detect NVIDIA GPU -> cu128 vs cpu
    $hasGpu = Test-NvidiaGpu
    $extra = if ($Device -eq "cpu") { "cpu" } elseif ($hasGpu) { "cu128" } else { "cpu" }
    if ($extra -eq "cu128") {
        Write-Host (U "[OK] \u68c0\u6d4b\u5230 NVIDIA \u663e\u5361 -> \u5c06\u5b89\u88c5 CUDA 12.8 (cu128, bf16) \u52a0\u901f\u73af\u5883\u3002") -ForegroundColor Green
    } else {
        Write-Host (U "[!] \u672a\u68c0\u6d4b\u5230 NVIDIA \u663e\u5361 -> \u5c06\u5b89\u88c5 CPU \u73af\u5883\uff08CPU \u63a8\u7406\u8f83\u6162\uff0c\u6709 N \u5361\u8bf7\u786e\u8ba4\u5df2\u88c5\u663e\u5361\u9a71\u52a8\uff09\u3002") -ForegroundColor Yellow
    }

    if ($DryRun) {
        Write-Host "[DRY-RUN] Auto-install plan: target=$targetDir extra=$extra proxy=$chosenProxy cnMirrors=$useCnMirrors"
        return $null
    }

    $uvExe = Ensure-PortableUv $chosenProxy
    $gitExe = Ensure-PortableGit $chosenProxy

    # Keep domestic mirrors off proxy so 2.8 GB PyTorch wheel doesn't burn user's proxy quota!
    $env:NO_PROXY = "127.0.0.1,localhost,pypi.tuna.tsinghua.edu.cn,mirrors.aliyun.com,mirror.nju.edu.cn,registry.npmmirror.com"

    # Step 1: Clone Aratako/Irodori-TTS-Server if not already present
    $pyprojectPath = Join-Path $targetDir "pyproject.toml"
    $activeGhMirror = ""
    if (-not (Test-Path -LiteralPath (Join-Path $targetDir "src\irodori_openai_tts") -PathType Container)) {
        Write-Host ((U "[*] \u6b63\u5728\u62c9\u53d6\u5b98\u65b9\u670d\u52a1\u7aef\u4ed3\u5e93 Aratako/Irodori-TTS-Server -> ") + $targetDir) -ForegroundColor Cyan
        $parentOfTarget = Split-Path -Parent $targetDir
        if ($parentOfTarget -and -not (Test-Path -LiteralPath $parentOfTarget)) {
            New-Item -ItemType Directory -Path $parentOfTarget -Force | Out-Null
        }

        $cloned = $false
        $attempts = New-Object System.Collections.Generic.List[hashtable]
        if ($chosenProxy) {
            $attempts.Add(@{ Proxy = $chosenProxy; Mirror = ""; Label = "Proxy ($chosenProxy)" })
        }
        if ($useCnMirrors) {
            $attempts.Add(@{ Proxy = ""; Mirror = "https://ghfast.top/"; Label = "CN GitHub Mirror (ghfast.top)" })
            $attempts.Add(@{ Proxy = ""; Mirror = "https://gh-proxy.com/"; Label = "CN GitHub Mirror (gh-proxy.com)" })
        }
        $attempts.Add(@{ Proxy = ""; Mirror = ""; Label = "Direct GitHub" })

        foreach ($att in $attempts) {
            Write-Host ("    -> Trying " + $att.Label + " ...")
            if ((Test-Path -LiteralPath $targetDir) -and -not (Test-Path -LiteralPath (Join-Path $targetDir "src"))) {
                Remove-Item -LiteralPath $targetDir -Recurse -Force -ErrorAction SilentlyContinue
            }
            Set-EphemeralGitTransport $att.Proxy $att.Mirror
            & $gitExe clone --depth 1 "https://github.com/Aratako/Irodori-TTS-Server.git" $targetDir
            if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath (Join-Path $targetDir "src\irodori_openai_tts") -PathType Container)) {
                $cloned = $true
                $chosenProxy = $att.Proxy
                $activeGhMirror = $att.Mirror
                break
            }
        }
        if (-not $cloned) {
            Exit-Fail (U "\u62c9\u53d6 GitHub \u4ed3\u5e93 Aratako/Irodori-TTS-Server \u5931\u8d25\uff01\u4e2d\u56fd\u5927\u9646\u7f51\u7edc\u901a\u5e38\u9700\u8981\u5f00\u542f\u4ee3\u7406\uff08\u5982 Clash 7890 / v2ray 10809\uff09\uff0c\u5f00\u542f\u540e\u518d\u53cc\u51fb 3-\u542f\u52a8\u8bed\u97f3.cmd \u5373\u53ef\u7ee7\u7eed\u3002")
        }
    } else {
        # Repo already exists; configure transport for git dependencies inside uv sync
        if ($chosenProxy) {
            Set-EphemeralGitTransport $chosenProxy ""
        } elseif ($useCnMirrors) {
            # Quick probe whether direct github works; if not, set ghfast mirror for uv's git dependencies
            $ghOk = Invoke-CurlText "https://github.com/Aratako/Irodori-TTS.git/info/refs?service=git-upload-pack" ""
            if (-not $ghOk) {
                $activeGhMirror = "https://ghfast.top/"
                Set-EphemeralGitTransport "" $activeGhMirror
            }
        }
    }

    # Step 2: Install Python 3.12 via uv
    Write-Host (U "[*] \u6b63\u5728\u51c6\u5907 Python 3.12 \u72ec\u7acb\u8fd0\u884c\u73af\u5883...") -ForegroundColor Cyan
    $pyInstalled = $false
    if ($useCnMirrors) {
        $env:UV_PYTHON_INSTALL_MIRROR = "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone"
        & $uvExe python install 3.12
        if ($LASTEXITCODE -eq 0) { $pyInstalled = $true }
    }
    if (-not $pyInstalled) {
        Remove-Item Env:\UV_PYTHON_INSTALL_MIRROR -ErrorAction SilentlyContinue
        & $uvExe python install 3.12
        if ($LASTEXITCODE -ne 0) {
            Exit-Fail (U "uv \u5b89\u88c5 Python 3.12 \u5931\u8d25\uff0c\u8bf7\u68c0\u67e5\u7f51\u7edc\u8fde\u63a5\u6216\u5f00\u542f\u4ee3\u7406\u540e\u91cd\u8bd5\u3002")
        }
    }

    # Step 3: Run uv sync --extra <cu128|cpu> (prefer Tsinghua PyPI + NJU PyTorch mirror, fallback official)
    Write-Host ((U "[*] \u6b63\u5728\u5b89\u88c5 Irodori-TTS v5 \u4e0e PyTorch (") + $extra + (U ") \u4f9d\u8d56\uff08\u9996\u6b21\u4e0b\u8f7d\u7ea6 2.8 GB\uff0c\u8bf7\u8010\u5fc3\u7b49\u5f85\uff09...")) -ForegroundColor Cyan
    Push-Location $targetDir
    $origPyproject = [System.IO.File]::ReadAllText($pyprojectPath, [System.Text.Encoding]::UTF8)
    $synced = $false
    try {
        if ($useCnMirrors) {
            $env:UV_DEFAULT_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple"
            $patched = $origPyproject.Replace("https://download.pytorch.org/whl", "https://mirror.nju.edu.cn/pytorch/whl")
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllText($pyprojectPath, $patched, $utf8NoBom)
            & $uvExe sync --python 3.12 --extra $extra
            if ($LASTEXITCODE -eq 0) {
                $synced = $true
            } else {
                Write-Host (U "[!] \u56fd\u5185\u955c\u50cf\u540c\u6b65\u672a\u5b8c\u6210\uff0c\u6b63\u5728\u81ea\u52a8\u56de\u9000\u5b98\u65b9\u6e90\u91cd\u8bd5...") -ForegroundColor Yellow
                [System.IO.File]::WriteAllText($pyprojectPath, $origPyproject, $utf8NoBom)
            }
        }
        if (-not $synced) {
            Remove-Item Env:\UV_DEFAULT_INDEX -ErrorAction SilentlyContinue
            if (-not $chosenProxy -and $activeGhMirror) {
                # Also try second GitHub mirror if first mirror had git fetch hiccup
                Set-EphemeralGitTransport "" "https://gh-proxy.com/"
            }
            & $uvExe sync --python 3.12 --extra $extra
            if ($LASTEXITCODE -eq 0) { $synced = $true }
        }
    } finally {
        # Always restore clean upstream pyproject.toml
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($pyprojectPath, $origPyproject, $utf8NoBom)
        Pop-Location
    }

    if (-not $synced) {
        Exit-Fail (U "\u4f9d\u8d56\u5b89\u88c5\u672a\u5b8c\u6210\u3002\u82e5\u5361\u5728 GitHub \u4f9d\u8d56\u62c9\u53d6\uff0c\u5efa\u8bae\u5f00\u542f\u672c\u673a\u4ee3\u7406\uff08Clash/v2ray\uff09\u540e\u91cd\u65b0\u53cc\u51fb 3-\u542f\u52a8\u8bed\u97f3.cmd\uff08\u5df2\u4e0b\u8f7d\u7684\u7f13\u5b58\u4f1a\u81ea\u52a8\u7eed\u7528\uff09\u3002")
    }

    $resolved = Resolve-IrodoriLayout $targetDir
    if (-not $resolved) {
        Exit-Fail (U "\u5b89\u88c5\u5df2\u5b8c\u6210\u4f46\u672a\u68c0\u6d4b\u5230 .venv\\Scripts\\python.exe\uff0c\u8bf7\u68c0\u67e5\u78c1\u76d8\u7a7a\u95f4\u6216\u6740\u6bd2\u8f6f\u4ef6\u62e6\u622a\u3002")
    }
    if ($extra -eq "cpu" -and -not $Device) {
        $script:AutoSelectedCpu = $true
    }
    Write-Host (U "[OK] Irodori-TTS-Server (v5) \u81ea\u52a8\u90e8\u7f72\u6210\u529f\uff01") -ForegroundColor Green
    return $resolved
}

function Try-AutoExtractSplitModelPack {
    $seven = Find-FirstFile @(
        (Join-Path $env:ProgramFiles "7-Zip\7z.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "7-Zip\7z.exe")
    )
    if (-not $seven) {
        $cmd7 = Get-Command "7z.exe" -ErrorAction SilentlyContinue
        if ($cmd7) { $seven = $cmd7.Source }
    }
    if (-not $seven) { return "" }

    $searchDirs = @($Root, $ParentRoot, (Join-Path $env:USERPROFILE "Downloads"))
    $part1 = $null
    foreach ($sd in $searchDirs) {
        if ($sd -and (Test-Path -LiteralPath $sd -PathType Container)) {
            $hit = Get-ChildItem -LiteralPath $sd -Filter "mashiro-irodori-v5-*.7z.001" -File -ErrorAction SilentlyContinue |
                Sort-Object LastWriteTime -Descending | Select-Object -First 1
            if ($hit) { $part1 = $hit; break }
        }
    }
    if (-not $part1) { return "" }

    $destDir = Join-Path $Root "resources\tts\irodori-v5"
    Write-Host ""
    Write-Host ((U "[\u53d1\u73b0\u5206\u5377\u5305] \u68c0\u6d4b\u5230\u5df2\u4e0b\u8f7d\u7684\u771f\u767d\u8bed\u97f3\u6a21\u578b\u5206\u5377\uff1a") + $part1.FullName) -ForegroundColor Green
    if (-not $NonInteractive) {
        $ans = Read-Host ((U "\u662f\u5426\u7528 7-Zip \u81ea\u52a8\u89e3\u538b\u5230\u9ed8\u8ba4\u76ee\u5f55 ") + $destDir + " ? [Y/n]")
        if ($ans -and $ans.Trim().ToUpperInvariant() -eq "N") { return "" }
    }
    New-Item -ItemType Directory -Path $destDir -Force | Out-Null
    Write-Host (U "[*] \u6b63\u5728\u89e3\u538b\u771f\u767d v5 \u8bed\u97f3\u6a21\u578b\u5206\u5377\uff08\u7ea6 4.9 GB\uff0c\u8bf7\u7a0d\u5019\uff09...") -ForegroundColor Cyan
    & $seven x -y ("-o" + $destDir) $part1.FullName
    if ($LASTEXITCODE -eq 0) {
        Write-Host (U "[OK] \u771f\u767d v5 \u8bed\u97f3\u6a21\u578b\u5305\u81ea\u52a8\u89e3\u538b\u5b8c\u6210\uff01") -ForegroundColor Green
        return $destDir
    }
    Write-Host (U "[!] \u81ea\u52a8\u89e3\u538b\u5931\u8d25\uff0c\u8bf7\u786e\u8ba4 .7z.001 / .002 / .003 \u5206\u5377\u90fd\u5728\u540c\u4e00\u6587\u4ef6\u5939\u4e14\u5b8c\u6574\u3002") -ForegroundColor Red
    return ""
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

# ---- Defaults for Precision / Device -----------------------------------------
$script:AutoSelectedCpu = $false
if (-not $Device) { $Device = "cuda" }
if (-not $Precision) { $Precision = "bf16" }

# ---- Load saved paths (unless -Reconfigure) ----------------------------------
$saved = $null
if (-not $Reconfigure) { $saved = Read-JsonFile $PathsFile }

# ---- Step 1: Resolve or One-Click Deploy Irodori-TTS-Server ------------------
$irodori = $null
if ($AutoInstall) {
    $irodori = Install-IrodoriServer ""
    if ($DryRun -and -not $irodori) { exit 0 }
}

if (-not $irodori) {
    if ($IrodoriDir) {
        # Explicit -IrodoriDir passed: validate strictly and print exact diagnosis if invalid
        $irodori = Resolve-IrodoriLayout $IrodoriDir
        if (-not $irodori) {
            $diag = Diagnose-IrodoriCandidate $IrodoriDir
            Write-Host "[!] $($diag.Message)" -ForegroundColor Red
            if ($NonInteractive) {
                Exit-Fail "Invalid -IrodoriDir ($($diag.Kind)): $IrodoriDir"
            }
        }
    } else {
        $irodoriCandidates = New-Object System.Collections.Generic.List[string]
        if ($env:MASHIRO_IRODORI_DIR) { $irodoriCandidates.Add($env:MASHIRO_IRODORI_DIR) }
        if ($saved -and $saved.irodori_dir) { $irodoriCandidates.Add([string]$saved.irodori_dir) }
        if (-not $Reconfigure) {
            foreach ($p in @(
                (Join-Path $Root "Irodori-TTS-Server"),
                (Join-Path $Root "Irodori-TTS-5"),
                (Join-Path $ParentRoot "Irodori-TTS-Server"),
                (Join-Path $ParentRoot "Irodori-TTS-5"),
                "D:\Irodori-TTS-Server",
                "D:\Irodori-TTS-5",
                "E:\Irodori-TTS-Server",
                "E:\Irodori-TTS-5",
                "C:\Irodori-TTS-Server",
                "C:\Irodori-TTS-5"
            )) {
                if ($p) { $irodoriCandidates.Add($p) }
            }
        }
        foreach ($c in $irodoriCandidates) {
            $irodori = Resolve-IrodoriLayout $c
            if ($irodori) { break }
        }
    }
}

while (-not $irodori) {
    if ($NonInteractive) {
        Exit-Fail "Irodori-TTS-Server (v5) engine directory not found. Pass -IrodoriDir, -AutoInstall, or set MASHIRO_IRODORI_DIR."
    }
    Write-Host ""
    Write-Host (U "============================================================") -ForegroundColor Yellow
    Write-Host (U " [1/2] \u672c\u673a\u5c1a\u672a\u68c0\u6d4b\u5230\u53ef\u7528\u7684 Irodori-TTS-Server (v5) \u670d\u52a1\u7aef") -ForegroundColor Yellow
    Write-Host (U "============================================================") -ForegroundColor Yellow
    Write-Host (U " \u6ce8\u610f\uff1a\u8bf7\u52ff\u4e0b\u8f7d Aratako/Irodori-TTS \u7684 Release v4\uff08\u65e7\u7248\u67b6\u6784\u4e0d\u517c\u5bb9\uff09\uff01") -ForegroundColor Red
    Write-Host (U "  \u2022 \u76f4\u63a5\u6309\u3010\u56de\u8f66\u3011\u6216\u8f93\u5165 Y \uff1a\u4e00\u952e\u81ea\u52a8\u4e0b\u8f7d\u5e76\u5b89\u88c5\u5b98\u65b9 Irodori-TTS-Server (v5 + CUDA \u73af\u5883\uff0c\u652f\u6301\u56fd\u5185\u955c\u50cf/\u4ee3\u7406\uff0c\u65e0\u9700\u88c5 Git)") -ForegroundColor Green
    Write-Host (U "  \u2022 \u76f4\u63a5\u628a\u6587\u4ef6\u5939\u3010\u62d6\u8fdb\u6765\u3011 \uff1a\u5982\u679c\u4f60\u5df2\u7ecf\u88c5\u597d\u4e86\u5305\u542b .venv \u7684 Irodori-TTS-Server\uff0c\u62d6\u5165\u8def\u5f84\u56de\u8f66\u5373\u53ef")
    Write-Host (U "  \u2022 \u8f93\u5165 Q \u56de\u8f66            \uff1a\u9000\u51fa")
    $inp = Read-Host (U "\u8bf7\u9009\u62e9 [Y=\u4e00\u952e\u81ea\u52a8\u5b89\u88c5(\u9ed8\u8ba4) / \u62d6\u5165\u5df2\u6709\u76ee\u5f55 / Q=\u9000\u51fa"])
    $trimmed = if ($inp) { $inp.Trim() } else { "" }
    if (-not $trimmed -or $trimmed.ToUpperInvariant() -eq "Y" -or $trimmed.ToUpperInvariant() -eq "YES" -or $trimmed.ToUpperInvariant() -eq "A") {
        $irodori = Install-IrodoriServer ""
        if ($DryRun -and -not $irodori) { exit 0 }
        continue
    }
    if ($trimmed.ToUpperInvariant() -eq "Q") {
        Exit-Fail (U "\u7528\u6237\u5df2\u53d6\u6d88\u3002")
    }

    # User dragged or typed a folder path -> check or diagnose precisely!
    $irodori = Resolve-IrodoriLayout $trimmed
    if (-not $irodori) {
        $diag = Diagnose-IrodoriCandidate $trimmed
        Write-Host ""
        Write-Host "[!] $($diag.Message)" -ForegroundColor Red
        if ($diag.IsModelPack) {
            $script:RememberedModelFromStep1 = Clean-UserPath $trimmed
        } elseif ($diag.CanSyncInPlace -and $diag.ServerRoot) {
            $fixAns = Read-Host ((U "\u662f\u5426\u7acb\u5373\u5728\u8be5\u76ee\u5f55 (") + $diag.ServerRoot + (U ") \u4e00\u952e\u81ea\u52a8\u8865\u9f50 .venv \u865a\u62df\u73af\u5883\uff1f[Y/n"]))
            if (-not $fixAns -or $fixAns.Trim().ToUpperInvariant() -ne "N") {
                $irodori = Install-IrodoriServer $diag.ServerRoot
            }
        }
    }
}

if ($script:AutoSelectedCpu) {
    $Device = "cpu"
    $Precision = "fp32"
}

# ---- Step 2: Resolve Mashiro v5 voice model pack -----------------------------
$modelCandidates = New-Object System.Collections.Generic.List[string]
if ($ModelDir) {
    $modelPack = Resolve-ModelPack $ModelDir $irodori.RootDir
    if (-not $modelPack -and $NonInteractive) {
        Exit-Fail "Mashiro v5 voice model pack not found under -ModelDir (missing model.safetensors): $ModelDir"
    }
} else {
    if ($script:RememberedModelFromStep1) { $modelCandidates.Add($script:RememberedModelFromStep1) }
    if ($env:MASHIRO_V5_MODEL_DIR) { $modelCandidates.Add($env:MASHIRO_V5_MODEL_DIR) }
    if ($saved -and $saved.model_dir) { $modelCandidates.Add([string]$saved.model_dir) }
    if (-not $Reconfigure) {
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
    }
    $modelPack = $null
    foreach ($c in $modelCandidates) {
        $modelPack = Resolve-ModelPack $c $irodori.RootDir
        if ($modelPack) { break }
    }
}

if (-not $modelPack -and -not $DryRun) {
    $autoExtracted = Try-AutoExtractSplitModelPack
    if ($autoExtracted) {
        $modelPack = Resolve-ModelPack $autoExtracted $irodori.RootDir
    }
}

while (-not $modelPack) {
    if ($NonInteractive) {
        Exit-Fail "Mashiro v5 voice model pack not found (model.safetensors). Pass -ModelDir or extract into resources\tts\irodori-v5\."
    }
    Write-Host ""
    Write-Host (U "[2/2] \u5c1a\u672a\u627e\u5230\u300c\u771f\u767d v5 \u8bed\u97f3\u6a21\u578b\u5305\u300d(model.safetensors)\u3002") -ForegroundColor Yellow
    Write-Host (U "      \u8bf7\u628a GitHub Release \u4e0b\u8f7d\u7684 mashiro-irodori-v5-1.0.0.7z.001..003 \u7528 7-Zip \u89e3\u538b\u5230\uff1a")
    Write-Host ("      " + (Join-Path $Root "resources\tts\irodori-v5")) -ForegroundColor Cyan
    Write-Host (U "      \u6216\u8005\u628a\u5df2\u89e3\u538b\u7684\u6a21\u578b\u6587\u4ef6\u5939\u76f4\u63a5\u62d6\u8fdb\u672c\u7a97\u53e3\u56de\u8f66\uff08\u8f93\u5165 Q \u9000\u51fa\uff09\uff1a")
    $inp = Read-Host (U "\u8bf7\u62d6\u5165\u771f\u767d v5 \u6a21\u578b\u6587\u4ef6\u5939\uff08\u6216\u76f4\u63a5\u56de\u8f66\u91cd\u65b0\u626b\u63cf\u9ed8\u8ba4\u76ee\u5f55\uff09")
    $t = if ($inp) { $inp.Trim() } else { Join-Path $Root "resources\tts\irodori-v5" }
    if ($t.ToUpperInvariant() -eq "Q") { Exit-Fail (U "\u7528\u6237\u5df2\u53d6\u6d88\u3002") }
    # If user dragged the .7z.001 file itself!
    $cleanT = Clean-UserPath $t
    if ((Test-Path -LiteralPath $cleanT -PathType Leaf) -and ($cleanT -match "\.7z\.001$|\.7z$|\.zip$")) {
        $seven = Find-FirstFile @(
            (Join-Path $env:ProgramFiles "7-Zip\7z.exe"),
            (Join-Path ${env:ProgramFiles(x86)} "7-Zip\7z.exe")
        )
        if ($seven) {
            $destDir = Join-Path $Root "resources\tts\irodori-v5"
            New-Item -ItemType Directory -Path $destDir -Force | Out-Null
            Write-Host (U "[*] \u6b63\u5728\u8c03\u7528 7-Zip \u89e3\u538b\u4f60\u62d6\u5165\u7684\u6a21\u578b\u5305...") -ForegroundColor Cyan
            & $seven x -y ("-o" + $destDir) $cleanT
            $cleanT = $destDir
        } else {
            Write-Host (U "[!] \u8bf7\u5148\u7528 7-Zip \u89e3\u538b\u8be5\u538b\u7f29\u5305\uff0c\u518d\u62d6\u5165\u89e3\u538b\u540e\u7684\u6587\u4ef6\u5939\u3002") -ForegroundColor Red
            continue
        }
    }
    $modelPack = Resolve-ModelPack $cleanT $irodori.RootDir
    if (-not $modelPack) {
        Write-Host (U "[!] \u5728\u8be5\u6587\u4ef6\u5939\u4e0b\u672a\u627e\u5230 model.safetensors\uff0c\u8bf7\u786e\u8ba4\u5206\u5377\u5df2\u5b8c\u6574\u89e3\u538b\u3002") -ForegroundColor Red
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
    Write-Host ((U "[OK] Irodori-TTS v5 \u8bed\u97f3\u670d\u52a1\u5df2\u5728\u8fd0\u884c (") + $endpoint + (U ")\uff0c\u65e0\u9700\u91cd\u590d\u542f\u52a8\u3002")) -ForegroundColor Green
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
    Write-Host (U "[!] \u5f53\u524d\u670d\u52a1\u7aef\u76ee\u5f55\u7684 Python \u73af\u5883\u7f3a\u5c11 irodori_openai_tts \u4f9d\u8d56\u3002") -ForegroundColor Yellow
    if (-not $NonInteractive) {
        $repairAns = Read-Host (U "\u662f\u5426\u7acb\u5373\u4f7f\u7528 uv \u81ea\u52a8\u4fee\u590d\u5b89\u88c5\u4f9d\u8d56\uff1f[Y/n"])
        if (-not $repairAns -or $repairAns.Trim().ToUpperInvariant() -ne "N") {
            $irodori = Install-IrodoriServer $irodori.RootDir
            Set-Location $irodori.RootDir
            [Environment]::CurrentDirectory = $irodori.RootDir
            if ($irodori.PythonPath) { $env:PYTHONPATH = $irodori.PythonPath }
        } else {
            Exit-Fail "Python in $($irodori.RootDir) cannot import 'irodori_openai_tts'."
        }
    } else {
        Exit-Fail "Python in $($irodori.RootDir) cannot import 'irodori_openai_tts'."
    }
}

Write-Host ((U "[i] \u6b63\u5728\u542f\u52a8 Irodori-TTS v5 \u8bed\u97f3\u670d\u52a1 (") + $endpoint + (U ")\uff0c\u9996\u6b21\u52a0\u8f7d\u6a21\u578b\u7ea6\u9700 30-70 \u79d2...")) -ForegroundColor Cyan
Write-Host (U "[i] \u4f7f\u7528\u8bed\u97f3\u671f\u95f4\u8bf7\u4fdd\u6301\u672c\u7a97\u53e3\u5f00\u542f\uff1b\u6309 Ctrl+C \u6216\u5173\u95ed\u7a97\u53e3\u5373\u53ef\u505c\u6b62\u8bed\u97f3\u670d\u52a1\u3002") -ForegroundColor Cyan
& $irodori.PythonExe -u -m irodori_openai_tts --host $BindHost --port $Port
$rc = $LASTEXITCODE
Write-Host ""
Write-Host "[tts] Irodori-TTS v5 exited with code $rc"
if (-not $NoPause -and -not $NonInteractive) {
    Read-Host (U "\u6309\u56de\u8f66\u952e\u5173\u95ed\u7a97\u53e3 (Press Enter to close)") | Out-Null
}
exit $rc
