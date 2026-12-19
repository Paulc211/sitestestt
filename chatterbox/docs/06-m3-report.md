# M3 report: personas and the BanterEngine

Date: 2026-12-19. Status: complete, awaiting review before M4 (Director and key moments).
Phase 1 rules held: mock providers only, no API keys, no paid calls, no real provider requests,
no model downloads. Nothing was purchased and no account was created.

## 1. What M3 delivers

- **Six personas as data, not code.** Each lives in `config/personas/<id>.yaml` as a *voice bible*
  (identity, voice rules, interests, relationships, examples, catchphrases, words it never says)
  plus a *line bank* in `config/personas/banks/<id>.yaml`. Editing a persona is editing a text file.
  The loader rejects bad data with a readable error: a bank line that uses a blacklisted word, a
  duplicate line, an unknown trigger, a missing slot, a relationship to a persona that does not
  exist.
- **A BanterEngine** that picks a line for a persona and a trigger, fills the slots
  (`{name} {car} {place} {crashes} {said} {game} {minutes} {other}`), honours the roast level
  (roast lines carry a `heat=NN:` prefix and are skipped above the slider), honours the language
  slider (Spanish, Spanglish or English version of the bank), and never repeats itself: a line is
  out for 45 minutes after use, and any text too similar to what the room said in the last 30
  minutes is rejected (trigram overlap above 0.5). Catchphrases are rationed the same way.
- **Running jokes.** The engine schedules *callbacks*: something the streamer said can come back
  from a persona minutes later ("didn't you say you never crash on this corner"). It also keeps
  `jokes` in SQLite so a joke that landed can be reused in a later session, at most once per 20
  minutes and never inside the anti-repeat window.
- **Bits.** Five short scripted exchanges between two or three personas (`bits.yaml`): Tony and
  DeeDee arguing over the streamer, Marcus lecturing, Nessa's lore check, the "one more" debate, the
  cop debate. A bit only starts when every participant is enabled and its cooldown has passed.
- **A real ChatService.** Mic text is classified into a trigger (crash, death, win, cop, question,
  Spanish, driving, hype, story, menu, speech ...) by cheap heuristics, no model call. Speakers are
  chosen by interest x activity x recency x chance, capped by the Director's activity level
  (low 1, medium 2, high 3). Big moments always get at least one reaction; a lurker like Ray mostly
  stays quiet until something big happens. Replies arrive with natural staggered delays.
- **Model path and free path share one brain.** When the governor allows paid calls the reply goes
  through the ProviderGateway (the mock provider is asked to say the banter line, so cost, ledger
  and budget are exercised for real); when the budget is exhausted or the tier is `silent` the same
  line is spoken from the bank for free. Either way the persona, trigger, language and source are
  shown on the message (`llm:mock` vs `banter`).
- **Silence policy.** After `director.silence_nudge_minutes` of quiet, one persona nudges the
  streamer, or a bit starts. The nudge is rate-limited to once per quiet period.
- **Cast screen in the UI.** Persona cards with colour, handle, archetype, bank size and
  Spanish share; an *activity* slider and *mute* button; "voice bible" expands identity, voice
  rules, relationships, interest weights, example lines and a live sampler of lines per trigger.
  Mute and activity are stored as **overrides in the user's config copy**; the bible file is never
  written.
- **Memory and persistence.** Every reply is stored in `chat_messages` with session, persona,
  language, trigger, beat and source. `GET /api/chat` returns the recent log; the status payload
  carries a `cast` map.

## 2. The cast

| Persona | Archetype | Bank lines | Spanish or Spanglish | Default activity |
|---|---|---:|---:|---:|
| Chuy_505 | The Mexican Homie | 181 | 99% | 0.75 |
| DeeDee_plays | The Homie | 173 | 1% | 0.80 |
| GhostOfTony | The Troll | 171 | 0% | 0.75 |
| GTAnerd_Marcus | The GTA Nerd | 157 | 0% | 0.60 |
| Nessa_OG | The Regular | 169 | 34% | 0.55 |
| quiet_ray | The Lurker | 151 | 0% | 0.20 |

Total 1002 lines. Every bank covers all 16 line triggers (callbacks are generated, not banked).
Chuy's bank is written Spanish-first with Spanglish variants; Nessa code-switches about a third of
the time; the other four are English-only by design. The Director's `language_mix` slider scales
each persona's own mix: at 0 everyone speaks English (Chuy keeps a single English line, so he
nearly falls silent, see limitations), at 100 Chuy and Nessa go fully Spanish.

## 3. Files added or changed

| File | Why |
|---|---|
| `engine/personas/model.py` | Pydantic models for the voice bible, banks and bits; loader with validation; `Cast` with overrides |
| `engine/personas/banter.py` | `BanterEngine`: pick, sample, callbacks, bits, jokes, slot filling, language order, roast gate |
| `engine/director/antirepeat.py` | Trigram similarity and the time-windowed anti-repeat memory |
| `engine/chat/service.py` | Rewritten: classifier, speaker selection, replies, silence policy, persistence |
| `engine/app.py` | Loads the cast, starts the tick loop, cast endpoints, `GET /api/chat`, cast in status |
| `engine/settings/config.py` | `director.time_scale`, `cast.overrides`, `profile` (nickname, game); null overrides dropped on save |
| `engine/providers/mock.py` | Mock provider echoes `mock_text` so the model path speaks in-voice lines |
| `config/config.yaml` | New keys with comments; nothing removed |
| `config/personas/*.yaml`, `banks/*.yaml`, `bits.yaml` | The six voice bibles, six banks and five bits |
| `ui/src/screens/Cast.tsx`, `ui/src/app/api.ts` | Cast screen and typed API helpers |
| `ui/src/App.tsx`, `ui/src/app/ws.ts` | Live / Cast navigation, persona colours and trigger tags on chat bubbles |
| `tests/test_persona_loader.py`, `test_banter.py`, `test_antirepeat.py`, `test_chat_service.py` | New tests (section 4) |
| `tests/test_budget_zero.py`, `test_api.py`, `test_crash_recovery.py`, `conftest.py` | Updated for persona replies; all tests run with `time_scale 0` so reply delays do not slow the suite |

## 4. Test results

Full suite: **103 passed, 0 failed, 0 skipped** (three consecutive runs, ~8.4 s each), `ruff check`
and `ruff format --check` clean, `tsc --noEmit` and `vite build` clean.

| File | Tests | What it proves |
|---|---:|---|
| `test_persona_loader.py` | 7 | Six personas load; every bank has at least 150 lines and all triggers; Spanglish present for Chuy and Nessa and absent elsewhere; roast lines carry heat; bits reference real personas; prefix parsing; whole-word blacklist; 6 kinds of invalid data rejected with a readable error; overrides mute or adjust activity without touching the bible |
| `test_banter.py` | 8 | Pick matches trigger and fills slots; cooldown blocks reuse until it expires; roast heat respects the slider; language slider changes the language distribution; `sample()` has no side effects; callbacks fire when due; bits need all participants and respect cooldown; running jokes survive in SQLite and are rationed |
| `test_antirepeat.py` | 2 | Similarity metric; a **simulated two-hour run** (720 events across all triggers, all six personas, random roast and language levels) produces 600+ messages with no persona repeating a line within 30 minutes, no two messages from the same persona more similar than 0.5 within the window, fewer than 15% dry picks, every persona speaking, Spanglish present |
| `test_chat_service.py` | 6 (14 cases) | Classifier cases; crash gets in-voice reactions carrying persona fields; a muted persona never speaks and the mute survives a restart with the bible file byte-identical; Spanish input brings Chuy; cast endpoints (list, bible, sample, 404, 422, token required); silence nudge and callbacks via a fake clock |
| M1 and M2 suites | 80 | Unchanged in intent; updated to the new reply shape (`source` is `llm:mock` or `banter`, replies carry `handle` and `color`) |

Flakiness found and fixed during the final runs: the silence nudge chose speakers by chance like an
ordinary event, so once in a while nobody spoke. The nudge now always finds one voice
(`choose_speakers(..., at_least_one=True)`), which is also the right product behaviour.

## 5. Exit criteria (Phase 1 plan, Part D)

| Criterion | Evidence |
|---|---|
| 6 personas load | `test_six_personas_load_with_full_banks`; `GET /api/cast` returns six, status `cast` map |
| Each bank >= 150 lines | Smallest is quiet_ray at 151; largest Chuy at 181; asserted in the loader test |
| Anti-repeat holds over a 2-hour simulated run | `test_two_hour_run_never_repeats_itself` |
| Spanglish lines present for Chuy and Nessa | 180 of 181 and 58 of 169 lines; asserted; visible in the Cast screen |
| Open Cast, read each voice bible, see sample lines per trigger, mute a persona | Live check below, `docs/images/m3-cast.png` |

## 6. Live check (Linux, headless Chromium)

Engine started with `python -m engine.main --headless` against an empty data dir. The UI was
driven by Playwright: a greeting with a car and a place, a crash, a Spanish line; then the Cast
screen, one bible opened, Nessa muted.

- Replies came in voice with persona colour, trigger and language tags; the three events produced
  five replies from Marcus, Tony and Chuy (`docs/images/m3-live.png`). Chuy answered the Spanish
  line in Spanglish.
- Cast screen rendered six cards; Chuy's bible showed identity, voice rules, relationships,
  interests, examples and five sampled crash lines (`docs/images/m3-cast.png`).
- Muting Nessa wrote `cast.overrides.nessa_og.enabled: false` into the **user's** config copy in
  the data dir; the shipped `config/config.yaml` and her bible were untouched (verified with
  `git status`).
- No browser console errors. Engine log: one line (the startup banner).
- Resource use: 52 MB RSS at start, 55 MB after the session; **idle CPU 2% of one core** measured
  over 10 s from `/proc`. That is higher than M2's 0.13% because the chat tick loop now wakes every
  2 s. It is still negligible next to a game, but M4 will make the tick interval adaptive (slower
  when the room is quiet) and the number is recorded here so the change can be measured.

## 7. Limitations and notes for review

- **Chuy at `language_mix: 0`.** His bank has one English line, so with Spanish turned fully off he
  almost never speaks. That matches "Chuy is the Spanish voice", but if an English-only room should
  still have him, his bank needs English variants (data change only, no code).
- **Joke reuse gap** is effectively `max(20 min, anti-repeat window)` = 30 minutes, not 20. The
  constant is kept at 20 so a shorter window in config shortens the gap automatically.
- **The classifier is heuristic.** It catches the obvious (crash, death, cops, wins, questions,
  Spanish, named cars and places). Nuance such as sarcasm or a story that builds over several
  sentences waits for the Director (M4) and, later, a cheap model in the key-moment role.
- **Replies through the model path echo the banter line.** With mock providers that is the only
  honest option: it exercises the gateway, ledger and budget with in-voice text instead of lorem
  ipsum. A real provider would be sent the persona's voice bible and the line as a style anchor.
- **Timing is event-driven.** Reactions are delayed by small randomised offsets scaled by
  `director.time_scale`; tests run at 0. There is no reading of the game screen yet (vision is M5).
- **Windows.** Everything in this milestone is plain Python and YAML; nothing platform-specific was
  added. The M2 Windows checklist in `docs/05-m2-report.md` still applies unchanged.

## 8. What M4 will do

Director and key moments: a continuous "room temperature" model (how busy, how heated, how much
Spanish), key-moment detection that promotes a crash streak or a win to a bigger beat (more
speakers, a bit, a callback later), adaptive tick interval, roast and language sliders live in the
UI, and the per-session summary that feeds creator coaching in M6.
