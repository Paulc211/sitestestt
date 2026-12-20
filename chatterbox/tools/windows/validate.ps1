# CHATTERBOX - automated smoke run on this PC, with resource numbers.
#   powershell -ExecutionPolicy Bypass -File .\tools\windows\validate.ps1 [-KeepRunning] [-Speed 20]
#
# Starts the engine headless on a separate data dir (your real nights stay clean), plays the scripted
# night through the API, posts one line as if from the mic, ends the session (memory + review run),
# samples the engine's CPU and memory while busy and while idle, fetches the review, and writes
# tools\windows\validate-report.md. Send me that file. Nothing paid: mock providers only.
# -KeepRunning leaves the engine up afterwards so you can do the OBS overlay test against it.
param(
  [switch]$KeepRunning,
  [double]$Speed = 20,
  [string]$Scenario = "gta_session",
  [string]$DataDir = "",
  [int]$Port = 8711
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $root
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) { Write-Host "No .venv: run setup.ps1 first" -ForegroundColor Red; exit 1 }
$Url = "http://127.0.0.1:$Port"
if (-not $DataDir) { $DataDir = Join-Path $env:LOCALAPPDATA "CHATTERBOX-validation" }
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
$report = New-Object System.Collections.Generic.List[string]
function Add-Line($s) { $report.Add([string]$s); Write-Host $s }

if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
  Write-Host "Port $Port is already in use (the app is running?). Close it first, or pass -Port 8712." -ForegroundColor Red; exit 1
}
$log = Join-Path $PSScriptRoot "validate-engine.log"
$errlog = Join-Path $PSScriptRoot "validate-engine.err.log"
$env:CHATTERBOX_DATA_DIR = $DataDir
$t0 = Get-Date
$enginePid = 0
$proc = Start-Process -FilePath $venvPy -ArgumentList @("-m", "engine.main", "--headless", "--log-level", "info", "--port", "$Port") -PassThru -NoNewWindow -RedirectStandardOutput $log -RedirectStandardError $errlog
trap {
  Write-Host ("validate.ps1 failed: " + $_) -ForegroundColor Red
  if ($enginePid) { Stop-Process -Id $enginePid -Force -ErrorAction SilentlyContinue }
  if ($proc -and -not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
  Write-Host "Engine stopped."
  exit 1
}
function Get-Json($path) {
  # Invoke-RestMethod in PowerShell 5.1 decodes JSON without a charset as Latin-1 (accents came out
  # garbled on the first run); read the bytes and decode as UTF-8 ourselves.
  $r = Invoke-WebRequest -Uri ($Url + $path) -UseBasicParsing
  [Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray()) | ConvertFrom-Json
}
function Post($path, $body) {
  $json = if ($body) { $body | ConvertTo-Json -Compress } else { "{}" }
  $r = Invoke-WebRequest -Method Post -Uri ($Url + $path) -Headers $H -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($json)) -UseBasicParsing
  [Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray()) | ConvertFrom-Json
}
$health = $null
for ($i = 0; $i -lt 60; $i++) {
  Start-Sleep -Milliseconds 250
  try { $health = Get-Json "/api/health"; break } catch { }
}
if (-not $health) { Write-Host "Engine did not come up; see $errlog" -ForegroundColor Red; Stop-Process -Id $proc.Id -Force; exit 1 }
$startMs = [int]((Get-Date) - $t0).TotalMilliseconds
$token = (Get-Content (Join-Path $DataDir "engine.token") -Raw).Trim()
$H = @{ "X-Chatterbox-Token" = $token }
# On Windows .venv\Scripts\python.exe is a small launcher that runs the real interpreter as a child;
# the first run measured the launcher (4 MB, 0%). The engine reports its own pid in /api/health.
$enginePid = [int]$health.pid
function Sample($seconds, $label) {
  $p = Get-Process -Id $enginePid
  $c0 = $p.TotalProcessorTime.TotalSeconds; $s0 = Get-Date
  Start-Sleep -Seconds $seconds
  $p = Get-Process -Id $enginePid
  $el = ((Get-Date) - $s0).TotalSeconds
  $cpu = [math]::Round(($p.TotalProcessorTime.TotalSeconds - $c0) / $el * 100, 2)
  $rss = [math]::Round($p.WorkingSet64 / 1MB, 1)
  Add-Line ("| " + $label + " | " + $cpu + "% of one core | " + $rss + " MB |")
}

Add-Line "# CHATTERBOX Windows validation report"
Add-Line ""
Add-Line ("Date: " + (Get-Date -Format "yyyy-MM-dd HH:mm") + " - " + $health.platform + " - Python " + $health.python)
Add-Line ("Engine v" + $health.version + " up in " + $startMs + " ms - pid " + $health.pid + " (launcher pid " + $proc.Id + ") - UI build present: " + $health.ui + " - data dir: " + $health.data_dir)
$os = Get-CimInstance Win32_OperatingSystem; $cpu = Get-CimInstance Win32_Processor
Add-Line ("PC: " + $os.Caption + " - " + $cpu.Name + " - " + [math]::Round($os.TotalVisibleMemorySize / 1MB, 1) + " GB RAM")
$st = Get-Json "/api/status"
Add-Line ("Mode: " + $st.mode + " - roles: " + (($st.roles.PSObject.Properties | ForEach-Object { $_.Name + "=" + $_.Value }) -join ", ") + " - network guard: " + $st.network_guard)
Add-Line ""
Add-Line "## Resource use (engine process only)"
Add-Line ""
Add-Line "| Phase | CPU | RSS |"
Add-Line "|---|---|---|"
Sample 10 "idle, no session"
$null = Post "/api/session/start" $null
$null = Post "/api/scenario/play" @{ id = $Scenario; speed = $Speed }
$sc = Get-Json "/api/scenario"
$dur = [int]($sc.duration_s / $Speed) + 3
Sample ([math]::Min(20, $dur)) ("scenario playing at " + $Speed + "x")
# A line with a strong trigger (a crash, a question) so the room's reply is visible in the report. A plain
# statement is answered only about half the time by design (the Director prefers silence over filler).
$say = Post "/api/say" @{ text = "chat did you see that, I just crashed into the tunnel again, is this controller cursed or what"; source = "validate" }
Add-Line ("| posted a line via /api/say | live=" + $say.live + " | |")
$remaining = $dur - [math]::Min(20, $dur)
if ($remaining -gt 0) { Start-Sleep -Seconds $remaining }
$ended = Post "/api/session/end" $null
Sample 10 "idle after the session (memory + review done)"
Add-Line ""
Add-Line "## The session"
Add-Line ""
Add-Line ("Messages: " + $ended.summary.messages + " - moments: " + $ended.summary.moments + " - simulated API spend: $" + $ended.summary.api_spend_usd)
if ($ended.memory) { Add-Line ("Memory: lore " + $ended.memory.lore + ", promises " + $ended.memory.promises + ", jokes " + $ended.memory.jokes + ", clashes " + $ended.memory.clashes + " - model pass: " + $ended.memory.model_pass.note) }
if ($ended.review) { Add-Line ("Review: entertaining " + $ended.review.entertaining + "/100 - natural " + $ended.review.natural + "% - " + $ended.review.verdict + " - coaching pass: " + $ended.review.model_pass.note) }
$budget = Get-Json "/api/budget"
Add-Line ("Budget: month $" + $budget.spent_month_usd + " of $" + $budget.monthly_usd + " (simulated=" + $budget.count_simulated + ") - tier " + $budget.tier)
$ov = Invoke-WebRequest -Uri "$Url/overlay" -UseBasicParsing
Add-Line ("Overlay page: HTTP " + $ov.StatusCode + " - " + $ov.Content.Length + " bytes (the transparency test is in OBS, see docs/obs-setup.md)")
$chat = Get-Json ("/api/sessions/" + $ended.id)
Add-Line ""
Add-Line "## First lines of the night"
Add-Line ""
$chat.chat | Select-Object -First 8 | ForEach-Object { Add-Line ("- " + $_.handle + ": " + $_.text) }
Add-Line ""
Add-Line "## Engine log (warnings and errors)"
Add-Line ""
$warn = @(Get-Content $log, $errlog -ErrorAction SilentlyContinue | Where-Object { $_ -match "WARNING|ERROR|Traceback" })
if ($warn.Count -eq 0) { Add-Line "none" } else { $warn | Select-Object -First 30 | ForEach-Object { Add-Line ("    " + $_) } }
Add-Line ""
Add-Line "## Review (markdown)"
Add-Line ""
$mdResp = Invoke-WebRequest -Uri ("$Url/api/review/" + $ended.id + "?format=md") -UseBasicParsing
$md = [Text.Encoding]::UTF8.GetString($mdResp.RawContentStream.ToArray())
$report.Add($md)

$outPath = Join-Path $PSScriptRoot "validate-report.md"
$report | Set-Content -Path $outPath -Encoding UTF8
Write-Host ""
Write-Host "Report written to $outPath" -ForegroundColor Green
if ($KeepRunning) {
  Write-Host ("Engine left running (pid " + $enginePid + ") at $Url for the OBS test. Stop it with: Stop-Process -Id " + $enginePid + " -Force")
} else {
  Stop-Process -Id $enginePid -Force -ErrorAction SilentlyContinue
  Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
  Write-Host "Engine stopped."
}
