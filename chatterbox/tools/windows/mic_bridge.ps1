# CHATTERBOX - microphone bridge for the validation phase (opt-in; run it only while you test).
#   .\tools\windows\mic_bridge.ps1                 English dictation into the room
#   .\tools\windows\mic_bridge.ps1 -Culture es-MX  Spanish (needs that Windows speech recognizer installed)
#
# Uses Windows' own offline speech recognition (System.Speech, part of Windows, no account, no
# download, no cost) and posts every final phrase to the running engine at POST /api/say, where it
# flows through the bus exactly like typed speech and like real STT will in Phase 2. Nothing leaves
# this PC. It is a test harness, not the product's STT: accuracy is Windows dictation accuracy.
# Ctrl+C stops it.
param(
  [string]$Url = "http://127.0.0.1:8711",
  [string]$Culture = "en-US",
  [string]$Token = "",
  [string]$DataDir = "",
  [double]$MinConfidence = 0.3,
  [switch]$ShowLevel
)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Speech

if (-not $Token) {
  $dd = if ($DataDir) { $DataDir } else { Join-Path $env:LOCALAPPDATA "CHATTERBOX" }
  $tokenFile = Join-Path $dd "engine.token"
  if (Test-Path $tokenFile) { $Token = (Get-Content $tokenFile -Raw).Trim() }
  else { Write-Host "No token: start the engine first (run.ps1) or pass -Token / -DataDir" -ForegroundColor Red; exit 1 }
}
try { $health = Invoke-RestMethod -Uri "$Url/api/health" } catch { Write-Host "Engine not reachable at $Url (start run.ps1 first)" -ForegroundColor Red; exit 1 }
Write-Host ("Engine v" + $health.version + " on " + $health.platform)
$session = Invoke-RestMethod -Uri "$Url/api/session"
if ($session.state -ne "live") { Write-Host ("Session is '" + $session.state + "': press Start session in the app, or the room stays off air") -ForegroundColor Yellow }

# Pick the recognizer from the installed list (RecognizerInfo), exact culture first, then same language.
# Note: PowerShell variable names ignore case and a [string] parameter keeps its type, so the culture
# object must not go into a variable spelled like the -Culture parameter (the first Windows run hit that).
$wanted = $Culture.Trim()
$allRecognizers = @([System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers())
$recInfo = $allRecognizers | Where-Object { $_.Culture.Name -ieq $wanted } | Select-Object -First 1
if (-not $recInfo) {
  $langOnly = $wanted.Split('-')[0]
  $recInfo = $allRecognizers | Where-Object { $_.Culture.TwoLetterISOLanguageName -ieq $langOnly } | Select-Object -First 1
  if ($recInfo) { Write-Host ("No recognizer for " + $wanted + "; using " + $recInfo.Culture.Name) -ForegroundColor Yellow }
}
if (-not $recInfo) {
  Write-Host ("No Windows speech recognizer for " + $wanted + ". Installed: " + (($allRecognizers | ForEach-Object { $_.Culture.Name }) -join ', ')) -ForegroundColor Red
  Write-Host "Add one under Settings > Time & language > Speech (a Windows language feature, free)."
  exit 1
}
Write-Host ("Recognizer: " + $recInfo.Description + " (" + $recInfo.Culture.Name + ")")
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($recInfo)
$rec.LoadGrammar((New-Object System.Speech.Recognition.DictationGrammar))
$rec.SetInputToDefaultAudioDevice()
$rec.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(600)
$lang = if ($recInfo.Culture.TwoLetterISOLanguageName -ieq "es") { "es" } else { "en" }
$data = @{ Url = $Url; Token = $Token; Min = $MinConfidence; Lang = $lang }

$null = Register-ObjectEvent -InputObject $rec -EventName SpeechRecognized -SourceIdentifier cbx.final -MessageData $data -Action {
  $d = $Event.MessageData
  $r = $Event.SourceEventArgs.Result
  $text = $r.Text
  $conf = [math]::Round($r.Confidence, 2)
  if ($r.Confidence -lt $d.Min) { Write-Host ("  (low confidence " + $conf + ") " + $text) -ForegroundColor DarkGray; return }
  try {
    $body = @{ text = $text; language = $d.Lang; source = "winspeech" } | ConvertTo-Json -Compress
    $resp = Invoke-RestMethod -Method Post -Uri ($d.Url + "/api/say") -Headers @{ "X-Chatterbox-Token" = $d.Token } -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
    $tag = if ($resp.live) { "live" } else { "OFF AIR" }
    Write-Host ((Get-Date).ToString("HH:mm:ss") + " [" + $tag + " - " + $conf + "] " + $text)
  } catch { Write-Host ("  post failed: " + $_.Exception.Message) -ForegroundColor Red }
}
$null = Register-ObjectEvent -InputObject $rec -EventName SpeechRecognitionRejected -SourceIdentifier cbx.rejected -Action {
  Write-Host ("  (not understood) " + $Event.SourceEventArgs.Result.Text) -ForegroundColor DarkGray
}
if ($ShowLevel) {
  $null = Register-ObjectEvent -InputObject $rec -EventName AudioLevelUpdated -SourceIdentifier cbx.level -Action {
    $lvl = $Event.SourceEventArgs.AudioLevel
    if ($lvl -gt 0) { Write-Host ("  mic level " + ("#" * [math]::Min(40, [int]($lvl / 2.5)))) -ForegroundColor DarkGray }
  }
}

Write-Host ("Listening on the default microphone (" + $recInfo.Culture.Name + "). Talk to the room; Ctrl+C to stop.") -ForegroundColor Green
$rec.RecognizeAsync([System.Speech.Recognition.RecognizeMode]::Multiple)
try {
  while ($true) { Start-Sleep -Milliseconds 500 }
} finally {
  $rec.RecognizeAsyncCancel()
  Unregister-Event -SourceIdentifier cbx.final -ErrorAction SilentlyContinue
  Unregister-Event -SourceIdentifier cbx.rejected -ErrorAction SilentlyContinue
  Unregister-Event -SourceIdentifier cbx.level -ErrorAction SilentlyContinue
  $rec.Dispose()
  Write-Host "Mic bridge stopped."
}
