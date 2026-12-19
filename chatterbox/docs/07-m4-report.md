# M4 report: Director and scenario

Date: 2026-12-19. Status: complete, awaiting review before M5 (OBS overlay and sessions).
Phase 1 rules held: mock providers only, no API keys, no paid calls, no real provider requests,
no model downloads, nothing purchased. M3 personas, banks and the BanterEngine are unchanged.

## 1. What M4 delivers

- **A Director that decides; a ChatService that performs.** Everything that could make the room
  react is a *stimulus*: the streamer speaking, a scene event, silence, a persona's own message.
  The Director turns a stimulus into a *beat*: who speaks, in what order, after what pause,
  answering which message. The ChatService only performs beats. M3's speaker selection moved into
  the Director unchanged in spirit; the reason is that one place now owns pacing.
- **Pacing with a hard cap.** Each activity level has a cap of audience messages per
  stream-minute (`director.pace`: low 4, medium 8, high 14). The Director counts what was said in
  the last 60 s plus what it has already promised and plans only within what is left. Busy rooms
  damp everyone's chance to speak. Callbacks and bits obey the same cap; a bit that would not fit
  is not started and does not burn its cooldown.
- **Restraint.** At medium, more than a third of what happens gets no reaction at all. The
  Director writes a note when it holds back, visible in the event stream and `GET /api/room`.
- **Key moments.** A death, a win, three crashes within two minutes, wanted level 3, and a win
  within 90 s of a death (a comeback) are promoted: one extra voice (still within the cap), room
  heat jumps, a later callback is more likely, a `moments` row is written for the review screen,
  and the reply goes through the `chat.keymoment` role (so a stronger model can take it in
  Phase 2). Each kind has a 60 s cooldown.
- **Room state.** Heat (decays with a 90 s half-life), messages per minute, quiet time, crash
  streak, wanted level, car, place, the streamer's last notable sentence, and a per-persona
  session record: last spoke, message count, last message id, recent messages, who addresses it.
- **Stream clock.** One clock drives chat, Director, room, banter and anti-repeat. At 1x it is
  wall time; when a scenario plays at 20x the clock runs 20x, so cooldowns, pacing windows,
  silence timers and reply pauses stay consistent in stream seconds. Money stays on real time.
- **ScenarioPlayer and a scripted GTA session.** `scenarios/gta_session.json` is 13 minutes: 35
  spoken lines in English, Spanish and Spanglish, and 17 scene events (menu, locations, a crash
  streak, a wanted chase to level 3, a death, a comeback win, a five-minute quiet stretch). Play,
  pause, resume, stop and speed (1x to 50x) from the UI or the API; `tools/run_scenario.py` plays
  it headless and prints the chat and pacing statistics.
- **Scene events are scripted, not guessed.** They come from the scenario file and arrive as
  `scene.event` on the bus, the same shape a vision adapter will publish later. The microphone
  classifier still understands speech ("I crashed"), and a crash seen on screen then talked about
  counts once. Nothing reads the screen in Phase 1.
- **Live sliders.** Activity, Spanish mix and roast level change behaviour on the next beat with
  no restart. The Director panel shows pace, heat, busyness, beats and the last key moment.
- **Adaptive tick.** The loop runs every second while the room is live and every six seconds when
  nothing is going on, which took idle CPU from 2% (M3) back to 0.2% of one core.
- **Thread fields.** Every message now carries `id`, `reply_to` and `addressed_to`; scripted bits
  thread their steps (`↳ @handle` in the UI). This is the groundwork for spontaneous
  viewer-to-viewer conversation, see section 6 and `docs/adr/0001-conversation-threads.md`.

## 2. Files added or changed

| File | Why |
|---|---|
| `engine/director/director.py` | Stimulus, BeatStep, Beat; the Director: pacing, restraint, speaker choice, key moments, silence policy, `plan_reply` extension point |
| `engine/director/room.py` | RoomState and PersonaSession: the room's rolling memory |
| `engine/director/keymoments.py` | KeyMomentDetector |
| `engine/director/clock.py` | StreamClock |
| `engine/inputs/scenario_player.py` | Scenario loader with validation, player with play/pause/resume/speed/stop |
| `scenarios/gta_session.json` | The scripted session |
| `tools/run_scenario.py` | Headless runner with pacing statistics |
| `engine/chat/service.py` | Now the performer: stimuli in, beats performed, messages persisted with thread fields; negation-aware classifier; adaptive tick; drain fix (section 4) |
| `engine/app.py` | Shared clock, player, `GET /api/room`, scenario endpoints, director and scenario in status |
| `engine/settings/config.py`, `config/config.yaml` | `director.pace`, `director.key_moments` |
| `engine/memory/schema.sql`, `engine/memory/store.py` | `reply_to`, `addressed_to`, `key_moment` columns with migration for existing databases |
| `engine/personas/banter.py` | `start_bit(max_steps=)` so the Director only asks for bits it can afford |
| `ui/src/screens/DirectorPanel.tsx`, `App.tsx`, `app/ws.ts`, `app/api.ts` | Director panel, scenario controls, thread marks, key-moment badges, Director notes in the event stream, chat follows the newest message |
| `tests/sim.py`, `tests/test_director.py`, `tests/test_scenario.py` | New tests (section 3) |
| `docs/adr/0001-conversation-threads.md` | The architecture decision for future audience-to-audience conversation |

## 3. Test results

Full suite: **127 passed, 0 failed, 0 skipped**, `ruff check` and `ruff format --check` clean,
`tsc --noEmit` and `vite build` clean. Three consecutive runs green.

| File | Tests | What it proves |
|---|---:|---|
| `test_director.py` | 15 | Stream clock speed and freezing; room heat decay and windows; key moments (streak, comeback, cooldown, wanted); **pace cap holds at low, medium and high** over the full scenario, and no ordinary beat exceeds the level's speaker count; more activity means more chat; **at medium at least 30% of stimuli get no reaction**; **silence nudge cooldown honoured** over 20 quiet minutes; a key moment is recorded in `moments` and gets at most one extra voice; roast, Spanish and activity sliders change behaviour live with no restart; bits are threaded with `reply_to` and `addressed_to` in events and in the database; a persona message is a stimulus with a listen-only policy; scene events react, idle does not, a crash seen then spoken counts once; the tick interval adapts |
| `test_scenario.py` | 7 | The GTA scenario loads and lists; four kinds of invalid scenario are rejected with a readable message; the player plays, pauses (position holds, no events), resumes, finishes and resets the clock at 20x real time; the API lists scenarios, refuses writes without the token, plays, pauses, changes speed, resumes, reports state in status, exposes the room, stops |
| `test_chat_service.py` | +2 cases | Negated trigger words ("and not crash", "won't hit the wall") do not fire |
| M1 to M3 suites | 103 | Unchanged in intent; the silence-policy test now drives the shared stream clock |

Pacing tests run on a frozen clock (`tests/sim.py`): the 13-minute scenario replays instantly in
stream time, deterministic with a fixed seed. The real-time player is tested separately.

## 4. Headless runs (real time, 50x)

`python -m tools.run_scenario --speed 50 --activity <level>`, three to five runs each:

| Level | Cap/min | Busiest minute | Messages in 13 min | Stimuli with no reaction |
|---|---:|---:|---:|---:|
| low | 4 | 4 | 27 to 30 | 56% to 58% |
| medium | 8 | 8 | 44 to 49 | 36% to 38% |
| high | 14 | 13 | 65 | 20% |

Key moments found in every run: crash streak x3, mission passed, wanted level 3, wasted, comeback.
A callback from the quiet stretch brought back "they called backup for a parking ticket" four
minutes later.

**Bug found by these runs and fixed.** The headless runner stalled on roughly one run in three at
low activity. `py-spy` showed the event loop spinning inside `ChatService.drain()`: in Python 3.13
`asyncio.gather()` on a task that has already finished completes without yielding, and the
callback that removes the task from the service's set only runs on the next loop turn, so the
`while tasks: gather(tasks)` loop never gave the loop that turn. `drain()` now waits only on
pending tasks and yields once when none are pending. It is also what the engine calls at shutdown,
so this would have been a hang on exit on Windows too.

## 5. Live check (Linux, headless Chromium)

Engine started with `python -m engine.main --headless` on an empty data dir; UI driven by Playwright:
activity set to high, speed 20x, Play. After about 400 scenario seconds: Pause (position held at
403 s across 1.5 real seconds, no new events), activity to medium, Resume, run to the end.

- `docs/images/m4-live.png`: 20x run in progress, Director panel reading 11 of 14 messages per
  minute, heat 78%, last key moment "comeback", scenario at 6:35 of 13:20.
- Final state `finished` at 800 s; 64 chat rows, 6 marked as key moments; five moments recorded.
- No browser console errors; engine log clean.
- Resources: 53 MB RSS at start, 56 MB after the run. Idle CPU 0.2% of one core (20 s sample
  after 100 s of quiet), down from 2% in M3.

## 6. Architecture for future audience-to-audience conversation

The M3 review asked that M4 not block spontaneous viewer-to-viewer talk. What M4 put in place,
and what is still missing, is written up as a decision record in
`docs/adr/0001-conversation-threads.md`. In short:

| Needed later | In place now |
|---|---|
| One viewer answers another | `reply_to` and `addressed_to` on every message; bits already use them |
| Conversations develop without the streamer | A persona's message is a stimulus (`Director.observe_chat`); the policy there is "listen" today |
| Viewers keep identity, opinions and history | `RoomState.personas[pid]` in session; `facts` and `relationships` tables for across sessions (M6) |
| Disagree, tease, build on each other | Relationship kinds in the bibles; needs reply content per pair and stance |
| No runaway loops | The pace cap counts every step regardless of addressee; a thread-depth limit goes in the policy |
| Reference past conversations | Message ids persist; retrieval is M6 memory work |

Not built: the reply content and the reply policy themselves. That was the instruction: identify
the requirements, do not add the complexity yet.

## 7. Limitations and notes for review

- **The cap wins over a key moment.** If the room is already at its pace cap when a death lands,
  the Director records the moment and writes a "key moment held" note instead of speaking. You may
  prefer the opposite trade; it is one line in `Director._plan_reaction`.
- **Scenario time stamps.** At speeds other than 1x, chat message timestamps are stream time, so
  they run ahead of the wall clock. The ledger does not use the stream clock.
- **High activity and restraint.** At high only about one stimulus in five goes unanswered; that is
  by design for the top level. The 30% requirement is for medium.
- **One scenario.** More scripted sessions (a calm night, a Spanish-heavy night, a rage night) are
  data files; none were written yet.
- **Windows.** No platform-specific code was added. The M2 checklist still stands; the drain fix in
  section 4 removes a likely hang on exit there.
- **Vision remains a future milestone.** Scene events are scripted; nothing fakes perception from
  the microphone.

## 8. What M5 will do

OBS overlay and sessions: a transparent `/overlay` page for a Browser Source that shows the chat
with persona colours and key-moment flourishes, session start, pause and end from the UI with
persistence and reload, a mock OBS client that logs replay-buffer saves when a key moment or the
user marks a clip, and the first pass of the Memory screen's data (moments and transcript).
