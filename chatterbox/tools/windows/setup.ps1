# CHATTERBOX - Windows setup for the validation phase.
#   powershell -ExecutionPolicy Bypass -File .\tools\windows\setup.ps1 [-RunTests] [-SkipDesktop] [-RebuildUI]
#
# What it does: finds Python 3.11+, creates .venv, installs the engine and test tools from PyPI,
# tries the optional desktop extras (native window, OBS client, sound device), builds the UI if
# npm is present (otherwise the committed build in ui\dist is used), optionally runs the tests.
# What it never does: no API keys, no accounts, no paid services, no model downloads.
# Written on Linux without a Windows run; if a step fails, send me the output.

param(
  [switch]$RunTests,
  [switch]$SkipDesktop,
  [switch]$RebuildUI
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)   # tools\windows -> chatterbox
Set-Location $root
Write-Host "CHATTERBOX setup in $root"

function Find-Python {
  foreach ($cand in @(@("py", "-3.13"), @("py", "-3.12"), @("py", "-3.11"), @("py", "-3"), @("python"), @("python3"))) {
    $exe = $cand[0]; $args = @($cand[1..($cand.Length - 1)] | Where-Object { $_ })
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { continue }
    try {
      $v = & $exe @args -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>$null
      if ($LASTEXITCODE -ne 0 -or -not $v) { continue }
      $parts = $v.Trim().Split('.')
      if ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 11) { return @{ exe = $exe; args = $args; version = $v.Trim() } }
    } catch { }
  }
  return $null
}

$py = Find-Python
if (-not $py) {
  Write-Host "Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/windows/ (tick 'Add python.exe to PATH') and run this again." -ForegroundColor Red
  exit 1
}
Write-Host ("Python {0} via {1} {2}" -f $py.version, $py.exe, ($py.args -join ' '))

$venvPy = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
  Write-Host "Creating .venv"
  & $py.exe @($py.args) -m venv .venv
}
& $venvPy -m pip install --upgrade pip --quiet
Write-Host "Installing the engine and test tools (PyPI only)"
& $venvPy -m pip install -e ".[dev]" --quiet
if (-not $SkipDesktop) {
  Write-Host "Installing optional desktop extras (native window via WebView2, OBS client for Phase 2, sound device)"
  try { & $venvPy -m pip install -e ".[desktop]" --quiet } catch {
    Write-Host "Desktop extras did not install: $_" -ForegroundColor Yellow
    Write-Host "That is fine for validation: run.ps1 -Headless serves the app to your browser instead." -ForegroundColor Yellow
  }
}

$npm = Get-Command npm -ErrorAction SilentlyContinue
$haveDist = Test-Path (Join-Path $root "ui\dist\index.html")
if ($haveDist -and -not $RebuildUI) {
  # The committed build is what was tested; rebuilding here only dirties the git tree (seen on the first
  # Windows run: different asset hashes). Pass -RebuildUI after changing ui\src.
  Write-Host "Using the committed UI build in ui\dist (pass -RebuildUI to rebuild with npm)"
} elseif ($npm) {
  Write-Host "npm found: building the UI"
  Push-Location (Join-Path $root "ui")
  try { npm install --silent; npm run build --silent } finally { Pop-Location }
} else {
  Write-Host "No npm and no ui\dist: the engine will run but the app page will be missing. Install Node 20+ or pull the committed build." -ForegroundColor Yellow
}

if ($RunTests) {
  Write-Host "Running the test suite (about 30 s)"
  & $venvPy -m pytest -q
}

Write-Host ""
Write-Host "Done. Next:" -ForegroundColor Green
Write-Host "  .\tools\windows\doctor.ps1      read-only report about this PC (Python, ports, OBS, mic, speech, WebView2)"
Write-Host "  .\tools\windows\validate.ps1    automated smoke run with resource numbers -> tools\windows\validate-report.md"
Write-Host "  .\tools\windows\run.ps1         start the app (add -Headless to use your browser)"
Write-Host "  .\tools\windows\mic_bridge.ps1  feed Windows Speech Recognition (offline, free) into the room"
