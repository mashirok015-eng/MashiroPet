#requires -Version 5.1
<#
.SYNOPSIS
  Read API-KEY.txt and write the LLM settings into config.json (brain.*).

.DESCRIPTION
  MashiroPet reads config.json at startup, so no rebuild is needed.
  Supported keys in API-KEY.txt (one per line, KEY=VALUE, # comments allowed):
      API_KEY     (required)  - your LLM key
      BASE_URL    (optional)  - OpenAI-compatible endpoint, e.g. https://api.deepseek.com/v1
      MODEL       (optional)  - main model name
      AUX_MODEL   (optional)  - auxiliary model (memory/proactive)
      PROVIDER    (optional)  - provider label (kept for settings window display)
      API_MODE    (optional)  - chat_completions (default)

.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\set-api.ps1

.EXAMPLE
  .\set-api.ps1 -Root "D:\MashiroPet\dist\portable\MashiroPet" -NoPause
#>
param(
    [string]$Root = "",
    [string]$KeyFile = "API-KEY.txt",
    [string]$ConfigPath = "config.json",
    [switch]$NoPause
)

$ErrorActionPreference = "Stop"

if (-not $Root) { $Root = Split-Path -Parent $PSCommandPath }
if (-not [System.IO.Path]::IsPathRooted($KeyFile)) { $KeyFile = Join-Path $Root $KeyFile }
if (-not [System.IO.Path]::IsPathRooted($ConfigPath)) { $ConfigPath = Join-Path $Root $ConfigPath }

function Fail([string]$Message) {
    Write-Host "[X] $Message" -ForegroundColor Red
    if (-not $NoPause) { Write-Host ""; Read-Host "Press Enter to close" | Out-Null }
    exit 1
}

function Mask([string]$Value) {
    if (-not $Value) { return "(empty)" }
    if ($Value.Length -le 12) { return $Value.Substring(0, 3) + "..." }
    return $Value.Substring(0, 6) + "..." + $Value.Substring($Value.Length - 4)
}

if (-not (Test-Path -LiteralPath $KeyFile)) {
    Fail "API-KEY.txt not found: $KeyFile"
}

$map = @{}
foreach ($line in [System.IO.File]::ReadAllLines($KeyFile)) {
    $text = $line.Trim()
    if ($text.Length -eq 0) { continue }
    if ($text.StartsWith("#") -or $text.StartsWith(";")) { continue }
    $eq = $text.IndexOf("=")
    if ($eq -lt 1) { continue }
    $name = $text.Substring(0, $eq).Trim().ToUpperInvariant()
    $value = $text.Substring($eq + 1).Trim().Trim('"').Trim("'")
    if ($value.Length -gt 0) { $map[$name] = $value }
}

$key = ""
if ($map.ContainsKey("API_KEY")) { $key = [string]$map["API_KEY"] }
$key = ($key -replace "\s", "").Trim()
if (-not $key) { Fail "API_KEY is empty - paste your key after 'API_KEY=' in API-KEY.txt" }
if ($key.Length -lt 8) { Fail "API_KEY looks too short ($($key.Length) chars)" }
if (-not $key.StartsWith("sk-")) {
    Write-Host "[!] warning: key does not start with 'sk-' (allowed, but double-check it)" -ForegroundColor Yellow
}

# ---- load / create config.json ------------------------------------------------
if (-not (Test-Path -LiteralPath $ConfigPath)) {
    $example = Join-Path $Root "config.example.json"
    if (Test-Path -LiteralPath $example) {
        Copy-Item -LiteralPath $example -Destination $ConfigPath -Force
        Write-Host "[i] config.json created from config.example.json"
    } else {
        $utf8Empty = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($ConfigPath, "{}", $utf8Empty)
        Write-Host "[i] config.json created (minimal)"
    }
}
try {
    $raw = Get-Content -LiteralPath $ConfigPath -Raw -Encoding UTF8
    $cfg = if ($raw.Trim().Length -gt 0) { $raw | ConvertFrom-Json } else { [pscustomobject]@{} }
} catch {
    Fail "config.json is not valid JSON: $($_.Exception.Message)"
}
if ($null -eq $cfg) { $cfg = [pscustomobject]@{} }

function Ensure-Prop($Object, [string]$Name) {
    if ($Object.PSObject.Properties.Name -contains $Name) { return }
    $Object | Add-Member -MemberType NoteProperty -Name $Name -Value ([pscustomobject]@{})
}
function Set-Prop($Object, [string]$Name, $Value) {
    if ($Object.PSObject.Properties.Name -contains $Name) { $Object.$Name = $Value }
    else { $Object | Add-Member -MemberType NoteProperty -Name $Name -Value $Value }
}

Ensure-Prop $cfg "brain"
if ($null -eq $cfg.brain) { $cfg.brain = [pscustomobject]@{} }

Set-Prop $cfg.brain "api_key" $key
$optional = @(
    @("BASE_URL", "base_url"),
    @("MODEL", "model"),
    @("AUX_MODEL", "aux_model"),
    @("PROVIDER", "provider"),
    @("API_MODE", "api_mode")
)
foreach ($pair in $optional) {
    if ($map.ContainsKey($pair[0])) { Set-Prop $cfg.brain $pair[1] $map[$pair[0]] }
}
if ($map.ContainsKey("BASE_URL") -and -not $map.ContainsKey("PROVIDER")) {
    Set-Prop $cfg.brain "provider" "custom"
}

$json = $cfg | ConvertTo-Json -Depth 100
$utf8 = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($ConfigPath, $json, $utf8)

Write-Host ""
Write-Host "[OK] wrote $ConfigPath" -ForegroundColor Green
Write-Host ("     brain.api_key  = " + (Mask $key))
if ($cfg.brain.PSObject.Properties.Name -contains "provider") { Write-Host ("     brain.provider = " + $cfg.brain.provider) }
if ($cfg.brain.PSObject.Properties.Name -contains "base_url") { Write-Host ("     brain.base_url = " + $cfg.brain.base_url) }
if ($cfg.brain.PSObject.Properties.Name -contains "model") { Write-Host ("     brain.model    = " + $cfg.brain.model) }
Write-Host ""
Write-Host "[!] Restart MashiroPet: close the running one, then start it again"
Write-Host "    (run.cmd / run-voice.cmd for the source checkout, 2-启动桌宠.cmd for the portable build)."
if (-not $NoPause) { Write-Host ""; Read-Host "Press Enter to close" | Out-Null }
exit 0
