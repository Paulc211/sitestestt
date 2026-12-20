# CHATTERBOX - start the app on Windows.
#   .\tools\windows\run.ps1            native window (needs the desktop extras from setup.ps1)
#   .\tools\windows\run.ps1 -Headless  serve only and open http://127.0.0.1:8711 in your browser
#   .\tools\windows\run.ps1 -DataDir C:\path   keep this run's data (sessions, memory) somewhere else
#   .\tools\windows\run.ps1 -Port 8712       if something else already uses 8711 (OBS source URL changes too)
param(
  [switch]$Headless,
  [string]$LogLevel = "warning",
  [string]$DataDir = "",
  [int]$Port = 8711
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) { Write-Host "No .venv yet: run .\tools\windows\setup.ps1 first" -ForegroundColor Red; exit 1 }
if ($DataDir) { $env:CHATTERBOX_DATA_DIR = $DataDir }
$dataShown = if ($DataDir) { $DataDir } else { Join-Path $env:LOCALAPPDATA "CHATTERBOX" }
Write-Host "Data dir: $dataShown  (engine.token, chatterbox.db, config copy live here)"
$url = "http://127.0.0.1:$Port"
if ($Headless) {
  Write-Host "Starting headless at $url (Ctrl+C stops it; the session is paused and recovered next start)"
  Start-Job -ScriptBlock { param($u) Start-Sleep -Seconds 2; Start-Process $u } -ArgumentList $url | Out-Null
  & $venvPy -m engine.main --headless --log-level $LogLevel --port $Port
} else {
  & $venvPy -m engine.main --log-level $LogLevel --port $Port
}
