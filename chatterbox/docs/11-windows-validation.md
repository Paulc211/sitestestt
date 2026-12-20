# Windows and OBS validation (Phase 1 close-out)

Phase 1 (M1 to M7) was built and tested on Linux with mock providers. Before anything real or paid
is discussed, the application itself has to be proven on the PC it is for: Windows, the real
desktop window, OBS, the microphone, and a real session next to GTA. This document is the plan,
the scripts that run it, and the template for reporting what happened.

Still in force: **mock providers only**. Nothing in this phase downloads a model, creates an
account, calls a paid API or needs a key. The one new piece of real input is Windows' own
offline speech recognizer, which ships with Windows and costs nothing (see step E).

## Why the cloud session cannot do this itself

This repository is being developed from a cloud session. That session can only run on your PC
when a folder of it is shared through Remote Control (Claude Desktop app → Settings → Claude Code
→ Remote Control, or `claude remote-control` in a terminal inside the project folder). Until
then, the scripts below are written to be run by you, and they write report files you send back.
Everything else (engine, UI, tests) stays verified here on Linux.

## What is new for this phase

| Change | Why |
|---|---|
| `tools/windows/setup.ps1` | One command: finds Python 3.11+, creates `.venv`, installs the engine, tries the desktop extras, builds the UI when Node is present or uses the committed build |
| `tools/windows/run.ps1` | Starts the app (`-Headless` serves only and opens the browser) |
| `tools/windows/doctor.ps1` | Read-only inventory of the PC: Python, Node, GPU, WebView2, audio devices, speech recognizers, OBS and its WebSocket port, firewall. Writes `doctor-report.txt` |
| `tools/windows/validate.ps1` | Automated smoke run on a separate data dir: start, scripted night, mic-path line, end, memory, review, CPU and RSS idle and busy. Writes `validate-report.md` |
| `tools/windows/mic_bridge.ps1` | Opt-in real microphone path using Windows' offline System.Speech dictation; posts what it hears to the engine |
| `POST /api/say` | Token-protected HTTP twin of the UI's typed "say" so a local bridge can feed speech |
| `GET /api/health` now reports platform, Python, pid, data dir, UI build presence, uptime | The validation report needs them |
| `ui/dist/` is committed | So the PC does not need Node to run the app. `setup.ps1` rebuilds it when npm is present. Removed from `.gitignore` for this reason; about 320 KB |

Nothing was moved or deleted. `tools/inspect_pc.ps1` (M1) still works; `doctor.ps1` supersedes it
with the checks this phase needs.

## Steps

Run PowerShell as your normal user (not administrator) in the project folder, after cloning the
branch `claude/wizardly-bohr-rmfj5m`. If scripts are blocked, prefix each command with
`powershell -ExecutionPolicy Bypass -File`.

### A. Install

```powershell
.\tools\windows\setup.ps1 -RunTests
```

Expected: a `.venv`, "engine imports OK", the desktop extras installed (if one fails the app
still runs headless), and the test suite green (165 tests). Send the console output if anything
is red.

### B. Inventory

```powershell
.\tools\windows\doctor.ps1
```

Read-only. Send `tools\windows\doctor-report.txt`. It tells us which microphone Windows will use,
whether WebView2 is present for the desktop window, whether OBS is installed and its WebSocket
port is on (Phase 2 needs it; nothing connects to it now), and the GPU.

### C. Automated smoke run

```powershell
.\tools\windows\validate.ps1 -KeepRunning
```

Uses `%LOCALAPPDATA%\CHATTERBOX-validation` so your real data dir stays clean. Plays the normal
scripted night at 20x, posts one line through the mic path, ends the session, and writes
`tools\windows\validate-report.md` with the engine's CPU and memory idle and busy, the first
lines of chat, any warnings from the log, and the full review. `-KeepRunning` leaves the engine
up for step D. Send the report.

### D. OBS overlay

With the engine still running from C (or start it with `run.ps1 -Headless`), follow
`docs/obs-setup.md` and work through its checklist. In particular:

- [ ] Browser Source at `http://127.0.0.1:8711/overlay` renders transparent over Game Capture (no black box).
- [ ] Start a session in the app and play a scenario (Live → scenario → play): cards appear in OBS within a second and fade after the ttl.
- [ ] Kill the engine and start it again: the source reconnects without refreshing.
- [ ] OBS Stats (View → Stats) while idle: the browser source's CPU stays negligible.
- [ ] Note the OBS version and whether "Shutdown source when not visible" hides and restores the messages.

### E. Microphone

Two levels, both free:

1. **Typed stand-in (already in the app).** The "Say something to chat" box at the top of the
   window is the M1 to M7 microphone. Confirm the room reacts to a typed line.
2. **Real microphone, offline.** In a second PowerShell window, with the engine running and a
   session live:
   ```powershell
   .\tools\windows\mic_bridge.ps1 -ShowLevel
   ```
   This uses `System.Speech`, Windows' built-in offline dictation recognizer. No download, no
   account, no network. It prints what it hears and posts each accepted phrase to `/api/say`
   with the language it recognized. Rejected (low-confidence) phrases are printed too. Try:
   - a plain English sentence about the game ("chat I just crashed into the wall")
   - a Spanish one with `-Culture es-ES` if you have the Spanish language pack installed
   - talking while GTA's audio is playing through speakers (does the recognizer pick it up?)

   Note the accuracy. This recognizer is far below what Phase 2 would use; the point is to prove
   the path mic → text → engine → room → overlay works on your PC, and to measure its CPU.

### F. A real session

The actual test: 20 to 30 minutes of GTA with OBS recording (not streaming is fine), the app
open, and the mic bridge on if step E worked. Talk to chat like you would on stream. Then end
the session in the app and open Review. Report:

| Measure | Where | Value |
|---|---|---|
| Engine CPU idle and while talking | Task Manager → Details → `python.exe` of `.venv` | |
| Engine RSS | same, Memory column | |
| Mic bridge CPU | `powershell.exe` running the bridge | |
| OBS browser source CPU | OBS Stats | |
| GTA frame rate with and without the app | the game's counter or OBS Stats | |
| Any dropped frames in OBS | OBS Stats | |

Then export the review (`http://127.0.0.1:8711/api/review?format=md` in a browser) and send it
with your own notes: did the room feel like a room, what was wrong, what did the review get
right or wrong about the night.

### G. Report back

Send `doctor-report.txt`, `validate-report.md`, the OBS checklist with ticks, the step E notes,
and the step F table and review. Anything that failed goes in with its console output.

## What is still mocked during this phase

- All AI roles (`chat`, `vision`, `memory`, `coaching`, `stt`) are the mock provider. The room's
  lines come from the line banks and Director; the memory and coaching "model passes" are priced
  and ledgered as simulated and write nothing.
- OBS replay-buffer saves are logged, not performed. The OBS WebSocket is not connected.
- Gameplay vision does not exist. The mic bridge is the only real input, and it is Windows'
  offline recognizer, not the Phase 2 speech-to-text.
- The simulated spend shown in the budget panel is exactly that; the real spend is $0.

## Results

### Step A, first run on the PC (2026-12-20)

Windows 11 PC "Paulos_PC", Python 3.13.7, Node 25.2.1 present. Install, desktop extras and UI build
all succeeded. Tests: **162 passed, 3 failed**. The failures:

| Test | Cause | Kind | Fix |
|---|---|---|---|
| `test_socket_module_only_used_by_netguard` | compared a Windows path with backslashes to a POSIX string | test bug | `as_posix()` |
| `test_netguard_blocks_asyncio_connections_too` | **real gap**: asyncio's `ProactorEventLoop` (Windows default) connects through `IocpProactor.connect` → `ConnectEx`, never calling `socket.connect`, so the guard did not see asyncio connections on Windows. The M2 report had listed this as unverified. | application (safety) | `netguard.install()` also wraps `IocpProactor.connect` on Windows; wrapper exercised on every platform by a new stand-in test |
| `test_overlay_renders_transparent_in_chromium` | skipped only when `node` is missing; the PC has node but not playwright | test environment | skip unless `require('playwright')` resolves |

The one application change is in `engine/safety/netguard.py` and only adds a second hook on
Windows; the socket wrapper, scope rules and behaviour elsewhere are unchanged. In Phase 1 nothing
opens an outbound connection anyway (mock providers), so the gap had no effect on the validation
runs; it matters for Phase 2 and is closed before then.

Also seen: `setup.ps1` rebuilt the UI because npm was present, producing different asset hashes and
a dirty git tree. It now uses the committed build unless `-RebuildUI` is passed.

After the fixes: **165 passed, 1 skipped** on the PC (the Chromium overlay test, no playwright there).
The suite took 4 min 39 s on the PC against 22 s on Linux; not investigated yet (likely real-time
antivirus scanning of the venv and SQLite flushes on NTFS). It does not affect the app.

### Step B, doctor (2026-12-20)

Windows 11 Home 26300, i7-11700F (8 cores), 16 GB, RTX 3060. Python 3.13.7 venv, engine imports,
all desktop extras present (`webview`, `sounddevice`, `obsws_python`, `keyring`), WebView2 runtime
159, Node 25 and npm 11. Port 8711 free; OBS installed but not running; OBS WebSocket not
listening (Phase 2 only). Audio: Elgato XLR Dock MK.2 microphone, Elgato virtual mixes, Insta360
Link 2 microphone. Windows' offline en-US recognizer present and it opened the default microphone.
Firewall on all profiles; no prompt expected or seen since the engine binds loopback only.

### Step C, smoke run (2026-12-20)

First attempt failed before writing anything: the report helper was named `R`, which is a built-in
PowerShell alias (Invoke-History), and aliases win over functions. Renamed; a trap now stops the
engine if the script fails after launching it (that run had left the engine running).

Second attempt ran end to end. Engine up in 1407 ms, data dir `%LOCALAPPDATA%\CHATTERBOX-validation`,
mode mock, all six roles mock, network guard installed. Scripted night at 20x: 49 messages, 5
moments, simulated spend $0.0015; memory pass 7 lore / 2 promises / 8 jokes / 1 clash; review built
(entertaining 30/100 on this run; the room is random per run); overlay page HTTP 200; **no warnings
or errors in the engine log**. Two defects in the script's own reporting:

- The CPU/RSS table measured 4 MB and 0% for every phase: on Windows `.venv\Scripts\python.exe` is a
  launcher that runs the real interpreter as a child, and the script sampled the launcher. It now
  samples the pid the engine reports in `/api/health`, and stops both processes.
- Accents in persona lines came out as mojibake (`Ã³rale`): PowerShell 5.1 decodes JSON without a
  charset as Latin-1. The script now decodes response bytes as UTF-8; the mic bridge sends UTF-8
  bytes for the same reason.

The `/api/say` line reached the engine (`live=True`, in the transcript, listed in the review) but got
no reply. Checked here: at that point in the scripted night a plain statement is answered in about
half of the runs; the Director's deliberate silence, not a fault. The validation line is now one
with a crash and a question so the reply is visible. Real CPU/RSS numbers: next run.

Remaining steps (D to G) are filled in as they are run.

## Rehearsal on Linux (2026-12-20)

The API sequence `validate.ps1` performs was replayed against a live engine here before the script
was committed (PowerShell itself cannot run in this environment, so the `.ps1` files are untested
until they run on the PC): health, status, start, `gta_session` at 50x, `/api/say`, end, memory
and review passes, budget, overlay page, session detail, review markdown. All responded as the
script expects; the engine log had no warnings. One bug surfaced and was fixed: starting the
engine with `--port` other than 8711 made the Host check refuse every request as a foreign host,
so a fallback port on the PC would have failed. The policy now follows the bound port
(regression test in `tests/test_security.py`), and `run.ps1` and `validate.ps1` take `-Port`.
