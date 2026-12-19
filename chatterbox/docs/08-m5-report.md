# M5 report: OBS overlay and sessions

Date: 2026-12-19. Status: complete, awaiting review before M6 (memory).
Phase 1 rules held: mock providers only, no API keys, no paid calls, no real provider requests,
no model downloads, nothing purchased.

## 1. What is real and what is mocked

| Real and usable now | Mocked, and labelled as such |
|---|---|
| `/overlay`: a transparent page for an OBS Browser Source. Live chat with persona colours, thread marks and key-moment highlight, fade-out, per-source options, auto-reconnect, read-only | **Replay buffer saves.** "Mark clip" and strong key moments ask the OBS client to save the replay buffer. The Phase 1 client logs the request and returns `saved: false`. The UI says "logged only, nothing saved" and every moment reads "replay not saved (mock OBS)" |
| Sessions: start, pause, resume, end; elapsed live time excludes pauses; the per-session budget, chat log, moments and overlay all follow the session | **OBS connection.** None. Status shows `mock · not connected`. `obs.mode: websocket` falls back to the mock and says so |
| Persistence: a page refresh reloads the log; closing the engine pauses the session; the next launch recovers it with the same id, spend and log | **Real OBS test.** Not done here: OBS does not run in this Linux container. `docs/obs-setup.md` has the Browser Source steps and the checklist for your PC |
| Sessions screen: past sessions with duration, messages, moments, API spend; each session's full log and moments | |
| Moments: Director key moments and user clips in one table, with who marked them and whether a replay was saved (never, in Phase 1) | |

## 2. What M5 delivers

- **The overlay page.** `ui/overlay.html` plus plain TypeScript, no React, 2.5 KB of script, served
  at `/overlay`. Transparent background, message cards only. Shows `↳ @handle` for threaded
  messages and a highlighted card for key moments. Options from `config.yaml` (`overlay:`) with
  per-source query overrides (position, scale, max, ttl, style, label). Clears on session start and
  end. It opens the engine WebSocket without authenticating, so a Browser Source can never be used
  to control the engine; writes from it get a 401.
- **Session lifecycle.** `live`, `paused`, `ended`. Paused means off air: speech and scene events
  are ignored, the silence policy sleeps, the scenario player pauses with it and resumes with it.
  Ending a session stops the scenario, drains in-flight replies and writes a summary (duration,
  messages, moments, API spend, model and local reply counts) to the row. Starting a session resets
  the per-session budget scope because the scope is the session id.
- **Persistence and recovery.** The engine no longer ends the session at shutdown; it pauses it.
  On the next start an open session is recovered, paused, with a `recovered` flag; the UI shows
  Resume and End. The chat log reloads from the store on every page load.
- **Clips.** "Mark clip" writes a `moments` row (`marked_by: user`, score = room heat) and calls
  `OBSClient.save_replay_buffer()`. Key moments with score at or above `obs.auto_clip_min_score`
  (0.85: crash streak, comeback) do the same with `marked_by: director`. Both publish
  `clip.marked` with the OBS result, which with the mock is `{mock: true, saved: false}`.
- **OBS client interface.** `engine/integrations/obs.py`: `status()`, `save_replay_buffer()`,
  `close()`. `MockOBS` is the only implementation. The real OBS WebSocket client (obsws-python,
  OBS 28+) is Phase 2 and will implement the same interface; nothing else changes.
- **Sessions screen and API.** `GET /api/sessions`, `GET /api/sessions/{id}` (log and moments),
  `GET /api/session`, `POST /api/session/{start|pause|resume|end}`, `GET /api/moments`,
  `POST /api/clip`. `POST /api/session/new` from M2 still works (end current, start another).
- **Header session bar.** State chip with live time, Start / Pause / Resume / End, Mark clip, and a
  plain-language note after each clip about what the mock did.
- **Default: no auto session.** The app starts off air until you press Start session (or Play on
  a scenario, which goes live). `session.auto_start: true` restores the old behaviour; the test
  suite uses it.

## 3. Files added or changed

| File | Why |
|---|---|
| `engine/sessions.py` | Rewritten: states, pause bookkeeping, recovery, history, summary |
| `engine/integrations/obs.py` | OBS client interface and the mock |
| `engine/app.py` | Session, clip, moments and sessions-history endpoints; `/overlay`; key-moment clip hook; pause instead of end at shutdown; scenario Play goes live |
| `engine/chat/service.py` | Off air when not live; key-moment hook; quiet timer restarts on resume |
| `engine/memory/schema.sql`, `store.py` | Session columns with migration |
| `engine/settings/config.py`, `config/config.yaml` | `session.auto_start`, `obs.auto_clip_*`, overlay options |
| `ui/overlay.html`, `ui/src/overlay/{main.ts,overlay.css}`, `ui/vite.config.ts` | The overlay page as a second build entry |
| `ui/src/screens/SessionBar.tsx`, `Sessions.tsx`, `App.tsx`, `app/ws.ts` | Session controls, Sessions screen, OBS card, log reload, chat column scrolls itself |
| `tools/check_overlay.cjs` | Headless Chromium transparency check used by a test and the live check |
| `docs/obs-setup.md` | Browser Source setup, options, what is mocked, PC checklist |
| `tests/test_sessions.py`, `tests/test_overlay.py`, `tests/test_crash_recovery.py` | New and updated tests |

## 4. Test results

Full suite: **137 passed, 0 failed, 0 skipped** (three consecutive runs, ~16 s), `ruff check`
and `ruff format --check` clean, `tsc --noEmit` and `vite build` clean.

| File | Tests | What it proves |
|---|---:|---|
| `test_sessions.py` | 7 | No session until started and the room is off air (speech ignored, clip refused); pause / resume / end with the right events, summary, history and detail, writes need the token; **a session survives an engine restart** with the same id, log and paused state; a clip writes a user moment and the mock OBS only logs (`saved: false`, `replay_saved: 0`, request counted in status); `websocket` mode falls back to the mock and says so; strong key moments request a replay save, weaker ones do not; scenario Play goes live and session pause pauses the scenario |
| `test_overlay.py` | 3 | `/overlay` served with the CSP and external scripts only; the overlay socket is read-only (writes get 401) while an authenticated client's chat reaches it; **real Chromium render: page corners fully transparent (alpha 0), the message card opaque, no console errors** |
| `test_crash_recovery.py` | updated | Spend survives a restart and belongs to the recovered session; ending it and starting another resets the per-session budget while the month keeps counting |
| M1 to M4 suites | 127 | Unchanged in intent |

The Chromium test is gated on `node` being installed; it ran here. It is the one environment
dependency in the suite and is reported, not silently skipped: pytest lists it as a skip when node
is absent.

## 5. Live check (Linux, headless Chromium)

Fresh data dir, engine headless. In the app: Start session, speed 20x, Play, Mark clip after
about 300 scenario seconds; overlay open in a second tab over a fake game gradient; session pause
from the header; Sessions screen; then the engine was killed and restarted.

- `docs/images/m5-live.png`: Live screen with the session chip, Mark clip and the clip note
  "replay save requested from mock OBS (logged only, nothing saved)".
- `docs/images/m5-overlay.png`: the overlay over a gradient, cards only, key-moment card
  highlighted (the gradient is injected for the picture; the page itself paints nothing there).
- `docs/images/m5-sessions.png`: Sessions screen with the paused session, its log and five
  moments, each saying "replay not saved (mock OBS)".
- Pausing the session from the header paused the scenario too (both read `paused`).
- After the restart: session `paused`, `recovered: true`, same id, 33 chat rows before and after,
  summary intact. Idle CPU with a paused session 0.2% of one core, RSS 56 MB. No console errors in
  the app or the overlay; engine log clean.
- Mock OBS: 2 replay-save requests logged (crash streak auto-clip and the user clip), 0 saved.

## 6. Limitations and notes for review

- **Not tested in real OBS.** The overlay was rendered in headless Chromium, which is the same
  engine family OBS uses for Browser Sources, but the real test is on your PC
  (`docs/obs-setup.md`, checklist at the end).
- **Timestamps at fast playback.** Messages and moments carry stream time, so at 20x they run
  ahead of the wall clock in the Sessions screen. At 1x they match. Carried over from M4.
- **Clip score.** A user clip's score is the room heat at that moment; it is a placeholder for the
  review screen's reaction scoring in M7.
- **One overlay layout.** Cards and compact. Streamer transcript lines on the overlay and event
  chips are not included; the overlay is audience-only on purpose.
- **Windows.** No platform-specific code. The shutdown path changed (pause instead of end), which
  is also what makes a crash recoverable.

## 7. Keeping the vision in view

Nothing in M5 moves the audience toward viewer-to-viewer conversation, persistent relationships
or screen understanding; it was not meant to. What it does is make the session the unit everything
hangs off: the overlay shows one session, the log and moments belong to it, and memory (M6) will
consolidate from it. The ADR from M4 still describes the path for conversation; vision remains
scripted scene events until a vision adapter exists.

## 8. What M6 will do

Memory: post-session consolidation (facts about the streamer, running jokes that landed, moments
worth recalling, persona-to-persona relationship notes) using the mock consolidation role;
retrieval into the BanterEngine and Director so the second night references the first; a Memory
screen to browse, edit and forget; and the first persona opinions that persist across sessions,
which is the memory half of audience-to-audience conversation.
