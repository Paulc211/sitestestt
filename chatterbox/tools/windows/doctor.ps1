# CHATTERBOX - read-only PC check for the validation phase. Changes nothing, installs nothing.
#   powershell -ExecutionPolicy Bypass -File .\tools\windows\doctor.ps1
# Writes tools\windows\doctor-report.txt. Send me that file.
$ErrorActionPreference = "SilentlyContinue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$out = Join-Path $PSScriptRoot "doctor-report.txt"
$lines = New-Object System.Collections.Generic.List[string]
function Add($s) { $lines.Add([string]$s); Write-Host $s }
function Section($t) { Add ""; Add ("=== " + $t + " ===") }

Section "SYSTEM"
$os = Get-CimInstance Win32_OperatingSystem
Add ("Windows: " + $os.Caption + " build " + $os.BuildNumber + " - RAM " + [math]::Round($os.TotalVisibleMemorySize / 1MB, 1) + " GB")
$cpu = Get-CimInstance Win32_Processor
Add ("CPU: " + $cpu.Name + " - " + $cpu.NumberOfCores + " cores / " + $cpu.NumberOfLogicalProcessors + " threads")
Get-CimInstance Win32_VideoController | ForEach-Object { Add ("GPU: " + $_.Name) }
Add ("Project: " + $root)

Section "PYTHON / NODE"
foreach ($c in @("py", "python", "python3")) {
  $cmd = Get-Command $c -ErrorAction SilentlyContinue
  if ($cmd) { $v = & $c --version 2>&1; Add ("$c -> " + $cmd.Source + "  (" + $v + ")") }
}
if (Get-Command py -ErrorAction SilentlyContinue) { Add ("py -0: " + ((& py -0 2>&1) -join ' | ')) }
$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (Test-Path $venvPy) { Add (".venv: " + (& $venvPy --version 2>&1)) ; Add ("  engine import: " + (& $venvPy -c "import engine, fastapi, uvicorn; print('ok', engine.__version__)" 2>&1)) ; Add ("  desktop extras: " + (& $venvPy -c "import importlib; print({m: bool(importlib.util.find_spec(m)) for m in ['webview','sounddevice','obsws_python','keyring']})" 2>&1)) }
else { Add ".venv: missing (run setup.ps1)" }
foreach ($c in @("node", "npm")) { $cmd = Get-Command $c -ErrorAction SilentlyContinue; if ($cmd) { Add ("$c " + (& $c --version 2>&1)) } else { Add "$c not found (fine: the committed ui\dist is used)" } }
Add ("ui\dist: " + (Test-Path (Join-Path $root "ui\dist\index.html")))

Section "ENGINE PORT 8711 / OBS"
$conn = Get-NetTCPConnection -LocalPort 8711 -State Listen -ErrorAction SilentlyContinue
if ($conn) { $p = Get-Process -Id $conn[0].OwningProcess; Add ("port 8711 in use by " + $p.ProcessName + " (pid " + $p.Id + ")") } else { Add "port 8711 free" }
$obs = Get-Process obs64, obs32 -ErrorAction SilentlyContinue
if ($obs) { Add ("OBS running: pid " + ($obs.Id -join ',')) } else { Add "OBS not running (start it for the overlay test)" }
$ws = Get-NetTCPConnection -LocalPort 4455 -State Listen -ErrorAction SilentlyContinue
Add ("OBS WebSocket (port 4455, Phase 2 only): " + $(if ($ws) { "listening" } else { "not listening (not needed for the overlay)" }))
$wv = (Get-ItemProperty "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" -ErrorAction SilentlyContinue).pv
if (-not $wv) { $wv = (Get-ItemProperty "HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}" -ErrorAction SilentlyContinue).pv }
Add ("WebView2 runtime (native window): " + $(if ($wv) { $wv } else { "not found; use run.ps1 -Headless and your browser" }))

Section "MICROPHONE / SPEECH"
Get-CimInstance Win32_SoundDevice | ForEach-Object { Add ("sound device: " + $_.Name + " - " + $_.Status) }
Get-PnpDevice -Class AudioEndpoint -Status OK -ErrorAction SilentlyContinue | ForEach-Object { Add ("audio endpoint: " + $_.FriendlyName) }
try {
  Add-Type -AssemblyName System.Speech
  $recs = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers()
  if ($recs.Count -eq 0) { Add "Windows Speech recognizers: none installed (Settings > Time & language > Speech)" }
  foreach ($r in $recs) { Add ("Windows Speech recognizer: " + $r.Culture.Name + " - " + $r.Description) }
  try {
    $eng = New-Object System.Speech.Recognition.SpeechRecognitionEngine
    $eng.SetInputToDefaultAudioDevice()
    Add "default microphone: opened OK by System.Speech"
    $eng.Dispose()
  } catch { Add ("default microphone: could not open (" + $_.Exception.Message + ")") }
} catch { Add ("System.Speech not available: " + $_.Exception.Message) }

Section "DATA DIR"
$dd = Join-Path $env:LOCALAPPDATA "CHATTERBOX"
if (Test-Path $dd) { Get-ChildItem $dd | ForEach-Object { Add ("  " + $_.Name + "  " + $_.Length + " bytes") } } else { Add "$dd does not exist yet (created on first run)" }

Section "FIREWALL"
Get-NetFirewallProfile | ForEach-Object { Add ($_.Name + ": " + $(if ($_.Enabled) { "on" } else { "off" })) }
Add "The engine binds 127.0.0.1 only; no inbound rule is needed and no prompt is expected."

$lines | Set-Content -Path $out -Encoding UTF8
Write-Host ""
Write-Host "Report written to $out" -ForegroundColor Green
