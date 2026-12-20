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

Third run, after the fixes (real numbers; the engine's own pid):

| Phase | CPU | RSS |
|---|---|---|
| idle, no session | 0% of one core | 58.8 MB |
| scripted night playing at 20x | 1.02% of one core | 59.5 MB |
| idle after memory + review | 0% of one core | 59.9 MB |

Engine up in 1466 ms. At 20x the engine did 13 minutes of stream in 40 s, so at real speed the
busy figure is about 0.05% of one core. 49 messages, 5 moments, memory 7/2/8/2, review built
(42/100 this run), overlay HTTP 200, no log warnings. Accents correct.

### Step D, OBS overlay (2026-12-20, by the user, on the PC)

Browser Source at `http://127.0.0.1:8711/overlay`, 1920x1080, over an Elgato HD60 X capture
(console feed). Screenshot: `docs/images/validation-obs-overlay.webp`.

- [x] Transparent over the capture, no black box; persona colours, key-moment card and a threaded
      reply all render in OBS's Chromium.
- [x] Cards appear as messages arrive; old ones fade, the stack does not grow.
- [x] Scene switched away and back: recent messages return.
- [x] Engine killed (Ctrl+C) and started again on the same data dir: the open session came back
      paused and the overlay reconnected by itself, the source untouched.
- [x] OBS Stats with the overlay running: 60.00 fps, 1.1 ms average render, 18 of 23,507 frames
      missed to rendering lag (0.1%), 0 skipped to encoding lag, OBS CPU 2.6%, OBS memory 389 MB.
- [ ] DevTools write-refusal check: not done by hand (covered by `tests/test_overlay.py`).

Also seen: the per-launch token did its job. After the restart, the old token in the shell was
refused with 401 until re-read from `engine.token`.

### Step E, microphone (2026-12-20, by the user)

`mic_bridge.ps1` with Windows' offline recognizer ("Microsoft Speech Recognizer 8.0 for Windows,
English - US") on the default microphone (Elgato XLR Dock MK.2). First attempt failed on a script
bug (the culture object was stored in a variable PowerShell treats as the `[string]` parameter
`$Culture`, so it was flattened to text); fixed to select a `RecognizerInfo` directly.

Result: the path works end to end. Two phrases were accepted and posted as live speech
(`/api/say`, source `winspeech`), the clearest being "hello" at 0.47 confidence. The level meter
showed a healthy signal. **Recognition quality is poor**: read-aloud sentences came back as word
salad at 0.15 to 0.35 confidence. This recognizer is a stand-in for the plumbing test only; the
product's speech-to-text is a Phase 2 decision (local model vs API, with costs). The bridge's own
CPU was not measured.

Typed input: a crash sentence with a question ("chat I just crashed into the tunnel again, is this
controller cursed") was classified `crash` and answered in character by Chuy_505 and GhostOfTony,
with DeeDee's running joke on top, then generic `speech`/`silence` fillers. The user's verdict:
"doesn't really react like regular people, they're just saying random shit". That is the mock
provider's ceiling, stated plainly: no model reads the words, so the room answers the category of
what was said, never the sentence. It is the central finding of this phase for the Phase 2
discussion, not a defect in the plumbing.

### Step F, real session with the game

Not run. The user's game reaches the PC as a capture-card feed (the screenshot shows a PlayStation
screen through an Elgato HD60 X; to be confirmed), so the game itself does not compete with the
engine for PC resources, and the engine's measured footprint (0% idle, about 60 MB) makes the
"alongside GTA and OBS" question moot for Phase 1. A 10 to 15 minute session with typed lines is
still worth doing once a real chat model is in, when "does the room feel like a room" has a
meaningful answer.

### Step G, milestone report

See "Milestone report" below.

## Milestone report (2026-12-20)

**What worked on the PC.** Install from scratch with `setup.ps1` (Python 3.13 venv, engine,
desktop extras incl. WebView2, UI build). Test suite: 165 passed, 1 skipped. Engine start in
about 1.4 s, headless, loopback only, no firewall prompt. Session start, scripted night, typed
speech, `/api/say`, session end, memory consolidation, review build, budget ledger with simulated
spend, review markdown export. Crash recovery (killed engine, session recovered paused). Per-launch
token enforcement. OBS overlay: transparent, live, fading, scene-switch safe, reconnects after an
engine restart, negligible cost in OBS (60 fps, 1.1 ms render, 2.6% OBS CPU). Microphone path from
Windows' recognizer through the bridge into the room.

**What failed and was fixed** (all in this branch, all documented above):

| Found | Kind | Fix |
|---|---|---|
| Network guard blind to asyncio connects on Windows (Proactor loop) | application, safety | second hook on `IocpProactor.connect`; stand-in test |
| `--port` other than 8711 refused every request as a foreign host | application, security | policy follows the bound port; regression test |
| Ctrl+C printed a traceback in headless mode | application, cosmetic | caught; one-line exit |
| Two tests assumed POSIX paths / playwright present | tests | `as_posix()`; skip unless playwright resolves |
| `validate.ps1` helper named `R` (built-in alias) | script | renamed; trap stops the engine on failure |
| `validate.ps1` measured the venv launcher, not the engine | script | sample the pid from `/api/health` |
| JSON decoded as Latin-1 by PowerShell 5.1 | script | decode bytes as UTF-8; UTF-8 request bodies |
| `mic_bridge.ps1` culture variable collided with its own parameter | script | select `RecognizerInfo` directly |
| `setup.ps1` rebuilt the UI and dirtied the tree | script | use committed `ui/dist` unless `-RebuildUI` |

**Measurements.** Engine: 0% CPU idle, 1.0% of one core while playing a night at 20x (about 0.05%
at real speed), 59 to 60 MB RSS throughout, +1 MB after memory and review. OBS with the overlay:
60 fps, 1.1 ms render, 0.1% missed frames, 0 encoder skips, 2.6% CPU, 389 MB. Test suite 4 min 39 s
on the PC vs 22 s on Linux (not investigated; does not affect the app).

**Microphone and OBS status.** OBS: validated by the user on the PC, all checklist items but the
manual DevTools check. Microphone: path validated; recognition quality unusable for the product
(expected; Windows' offline recognizer is a test harness). Real speech-to-text is Phase 2.

**Remaining manual tests.** A real session with the game on screen (step F), best done once a real
chat model is in. The bridge's CPU. Confirming the console-via-capture-card setup, which decides how
gameplay vision will look at the game later (the OBS capture feed rather than a PC game window).

**Still mocked.** All six AI roles. OBS replay-buffer saves (logged only). Gameplay vision (does
not exist). Real spend: $0.

**Ready for the next milestone?** Yes, with one caveat that is the point of the next discussion.
The machinery (Director, pacing, memory, overlay, review, budget gate, security) runs on the target
PC within budget and footprint. What it cannot do with mocks is answer a sentence, and the user felt
that immediately. The next milestone is therefore the provider decision: which real chat model, local
or API, at what cost per session, behind the existing gateway and budget gate. Nothing is activated,
purchased or downloaded until that is approved separately.

## Rehearsal on Linux (2026-12-20)

The API sequence `validate.ps1` performs was replayed against a live engine here before the script
was committed (PowerShell itself cannot run in this environment, so the `.ps1` files are untested
until they run on the PC): health, status, start, `gta_session` at 50x, `/api/say`, end, memory
and review passes, budget, overlay page, session detail, review markdown. All responded as the
script expects; the engine log had no warnings. One bug surfaced and was fixed: starting the
engine with `--port` other than 8711 made the Host check refuse every request as a foreign host,
so a fallback port on the PC would have failed. The policy now follows the bound port
(regression test in `tests/test_security.py`), and `run.ps1` and `validate.ps1` take `-Port`.
