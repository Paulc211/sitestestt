# CHATTERBOX - PC inspection script (read-only)
# Run in PowerShell on the gaming PC:  powershell -ExecutionPolicy Bypass -File .\inspect_pc.ps1
# Writes pc-report.txt next to this script. Nothing is installed or changed.

$ErrorActionPreference = "SilentlyContinue"
$out = Join-Path $PSScriptRoot "pc-report.txt"
$lines = New-Object System.Collections.Generic.List[string]
function Add($s) { $lines.Add($s) ; Write-Host $s }
function Section($t) { Add "" ; Add ("=== " + $t + " ===") }

Section "SYSTEM"
$os = Get-CimInstance Win32_OperatingSystem
Add ("Windows: " + $os.Caption + " build " + $os.BuildNumber)
Add ("RAM total GB: " + [math]::Round($os.TotalVisibleMemorySize / 1MB, 1))

Section "CPU"
$cpu = Get-CimInstance Win32_Processor
Add ("CPU: " + $cpu.Name)
Add ("Cores / threads: " + $cpu.NumberOfCores + " / " + $cpu.NumberOfLogicalProcessors)

Section "GPU"
Get-CimInstance Win32_VideoController | ForEach-Object {
  Add ("GPU: " + $_.Name + "  driver " + $_.DriverVersion)
}
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
  Add "nvidia-smi:"
  nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv | ForEach-Object { Add ("  " + $_) }
} else { Add "nvidia-smi not found (non-NVIDIA GPU or driver without CLI)" }

Section "DISK"
Get-PSDrive -PSProvider FileSystem | ForEach-Object {
  Add ($_.Name + ": free GB " + [math]::Round($_.Free / 1GB, 1) + " of " + [math]::Round(($_.Used + $_.Free) / 1GB, 1))
}

Section "DEV TOOLS"
foreach ($t in @("python", "py", "node", "npm", "git", "cargo", "rustc", "ffmpeg", "code")) {
  $c = Get-Command $t -ErrorAction SilentlyContinue
  if ($c) {
    $v = & $t --version 2>&1 | Select-Object -First 1
    Add ($t + ": " + $v + "   (" + $c.Source + ")")
  } else { Add ($t + ": not found") }
}
if (Get-Command py -ErrorAction SilentlyContinue) { Add "py -0p (installed Pythons):" ; py -0p 2>&1 | ForEach-Object { Add ("  " + $_) } }

Section "OBS"
$obsPaths = @("$env:ProgramFiles\obs-studio\bin\64bit\obs64.exe", "${env:ProgramFiles(x86)}\obs-studio\bin\64bit\obs64.exe")
$obs = $obsPaths | Where-Object { Test-Path $_ } | Select-Object -First 1
if ($obs) {
  Add ("OBS: " + $obs + "  version " + (Get-Item $obs).VersionInfo.ProductVersion)
} else { Add "OBS: not found in default locations" }
$wsCfg = "$env:APPDATA\obs-studio\plugin_config\obs-websocket\config.json"
if (Test-Path $wsCfg) {
  $cfg = Get-Content $wsCfg | ConvertFrom-Json
  Add ("obs-websocket: enabled=" + $cfg.server_enabled + " port=" + $cfg.server_port + " auth=" + $cfg.auth_required + "  (password NOT printed)")
} else { Add "obs-websocket config not found (OBS never run, or websocket never enabled)" }
$plugins = "$env:ProgramFiles\obs-studio\obs-plugins\64bit"
if (Test-Path $plugins) { Add ("OBS plugins: " + ((Get-ChildItem $plugins -Filter *.dll | Select-Object -ExpandProperty BaseName) -join ", ")) }

Section "AUDIO DEVICES"
Get-CimInstance Win32_SoundDevice | ForEach-Object { Add ("Audio: " + $_.Name + " [" + $_.Status + "]") }

Section "DISPLAY"
Get-CimInstance Win32_VideoController | ForEach-Object { Add ("Resolution: " + $_.CurrentHorizontalResolution + "x" + $_.CurrentVerticalResolution + " @ " + $_.CurrentRefreshRate + "Hz") }

$lines | Set-Content -Path $out -Encoding UTF8
Add ""
Add ("Report written to " + $out)
