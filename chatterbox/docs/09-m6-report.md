# M6 report: social memory

Date: 2026-12-20. Status: complete, awaiting review before M7 (creator coaching and review).
Phase 1 rules held: mock providers only, no API keys, no paid calls, no real provider requests,
no model downloads, nothing purchased. The one gateway call memory makes is to the **mock**
provider and is labelled as such everywhere it shows up.

## 1. What is real and what is mocked

| Real and usable now | Mocked, and labelled as such |
|---|---|
| **Consolidation** at session end: lore, promises, running jokes, stance clashes, stats and relationships are extracted locally from the transcript, chat log, moments and events, and written to a `memories` table | **The model pass.** After the local pass the Consolidator makes one `memory`-role gateway call through the budget gate with the night's digest. The mock provider echoes the digest back and **nothing from the reply is written**. It is priced like Sonnet, ledgered (`role=memory provider=mock`) and reported as `model_pass: {mock: true, note: "digest echoed back, nothing written from it"}` so the budget behaviour of the real pass is already exercised |
| **Recall** into the room: opening greetings that know how many nights you have shared, promise callbacks, lore and joke references, stance clashes between two personas who disagree on a topic, all rationed and never repeated within a night | **Opinions are authored data.** Each persona's stances come from its voice bible (`opinions:`), not from anything learned. The clashes between them are real, consistent across nights and counted; the opinions themselves do not yet change with what happens on stream |
| **Relationships** recomputed from history: persona to streamer (nights attended, interactions), persona to persona (interactions, shared nights, the seed note from the voice bible) | **Extraction is rule-based.** Promises ("I'm going to finish the Lester mission", "one more race") and stories ("my cousin", "my mom") are found by patterns in the transcript. A real `memory` pass would find more and phrase it better; Phase 1 finds the obvious ones and phrases them from templates |
| **Memory screen**: browse by kind and persona, search, edit the text, forget, restore, delete for good, forget a whole night or everything, see what was brought up tonight and the two relationship panels | **Scenario repetition.** The scripted session is identical every night, so night 3 produces the same lore as night 2 and the Consolidator merges it (count 2, "the three crashes on the same street in Vinewood, twice now"). With a real stream the lore differs by night |
| **Forget means forget**: a forgotten memory leaves the lists, the recall pool, and any line the Director already planned but has not spoken yet | |

## 2. What M6 delivers, in the terms of the brief

The brief asked for personas that feel like they have been hanging out with the same community
across streams, remembering running jokes, past interactions, disagreements, personalities and
relationships, and not a database of random facts. `docs/adr/0002-social-memory.md` is the
design; the short version:

- **Five kinds of memory, chosen for what an audience actually brings up.** `lore` (what happened
  that night: "the comeback right after dying in Vinewood", "the tunnel death", "the mom story"),
  `promise` (what you said you would do: "do one more mission and stop", kept or not), `joke`
  (a motif that has recurred enough to be a bit: "the plan", "the wall", "the pole"), `stance_clash`
  (two personas disagreed about a topic and will again) and `stat` (crashes, deaths, wins across
  all nights). There is no free-text "fact" kind on purpose.
- **Memory speaks in each voice.** Nothing is quoted from the database into chat. Every persona
  bank gained `lore`, `promise`, `joke` and `stance` lines with slots (`{lore}`, `{promise}`,
  `{nights}`, `{count}`, `{stance}`, `{total_crashes}`), so Tony says "you promised to do one more
  mission and stop. the promise has been noted and filed", Nessa says "the comeback right after
  dying in Vinewood. we remember. we always remember", and Chuy says "ya valió, the plan número 2".
  Ray still never uses an exclamation mark.
- **Rationed, so it reads as familiarity and not as a recap.** `memory.reference_chance 0.35`,
  at most 10 references a session, at least 150 s between them, a memory is not reused within
  45 min, and the same topic clashes once a night. In the 13-minute scenario night 2 produced 3 to
  4 references. The greeting beat on the first ordinary words of a night says how many nights you
  have shared ("night 2 besties"); if your first words are a crash, the room reacts to the crash.
- **Disagreements that persist.** Each voice bible holds opinions on seven topics (the Elegy, cops,
  skill, the Sultan, Sandy Shores, the tunnel, the Zentorno) with a side and a stance line. When a
  stimulus touches a topic, two personas on opposite sides speak in one thread, with the reply
  threaded to the first, and consolidation records the clash so the Memory screen shows "Tony and
  Marcus, 2 rounds about the Sultan". Night 3 has the same two voices on the same sides.
- **Relationships are aggregates, not notes to maintain.** Interactions and shared nights are
  recomputed from history at every consolidation; the Cast screen shows "8 exchanges over 1 night"
  under each relationship and "1 night attended" under each persona.
- **Keepers.** A promise is brought up by the persona who cares (Tony, Marcus, Ray); lore by Nessa
  and Ray; jokes by Tony, Chuy and Dee Dee. The interest weights in the voice bibles decide, so a
  memory step planned for the wrong voice is swapped to a keeper before it is spoken.
- **Toward audience-to-audience talk.** The stance clash is the first beat where two personas
  address each other about something other than the streamer's last action, and the memory
  kinds (`participants`, persona-to-persona relationship rows) give the Director what ADR 0001
  said it would need. Spontaneous persona-to-persona conversation that is not triggered by a
  stimulus is still future work.

## 3. Files added or changed

| File | Why |
|---|---|
| `docs/adr/0002-social-memory.md` | The design decision and its alternatives |
| `engine/memory/schema.sql`, `store.py` | `memories` table; `night`/`consolidated_at` on sessions, `kind`/`place`/`car` on moments, `topic` on chat, relationship aggregates; all as migrations |
| `engine/memory/consolidate.py` | Digest, local extraction, the mock model pass, write and merge rules, relationship recompute |
| `engine/memory/recall.py` | Candidates, rationing, keepers, slot filling, usage marks, list/edit/forget/restore |
| `engine/director/director.py` | Opening beat, stance clashes, memory steps on reactions and silence nudges, held key moments still recorded |
| `engine/chat/service.py` | Persists speech and scene events; performs memory and clash steps in voice; skips forgotten memories at perform time; `kind`/`topic`/`memory` on messages |
| `engine/sessions.py` | Night ordinal |
| `engine/personas/model.py`, `banter.py` | Opinions, motifs, new triggers and slots, `Cast.stance_pairs` |
| `engine/settings/config.py`, `config/config.yaml` | `memory:` section |
| `config/personas/*.yaml`, `banks/*.yaml`, `motifs.yaml` | Opinions, interest weights, memory lines in each voice, motif list |
| `engine/app.py` | Consolidate on end, `/api/memory*` routes, memory in status and cast payloads |
| `ui/src/screens/Memory.tsx`, `Cast.tsx`, `App.tsx`, `app/ws.ts`, `app/api.ts` | Memory screen, cast history and opinions, chat tags "↺ remembers · night N" and "⚡ topic" |
| `tools/run_scenario.py` | `--nights N` plays the scenario as consecutive sessions and marks memory lines |
| `tests/test_memory.py`, `tests/sim.py`, `tests/test_director.py`, `tests/test_crash_recovery.py` | New suite; `Sim.end()`; two existing tests adjusted (section 4) |

## 4. Test results

Full suite: **151 passed, 0 failed, 0 skipped** (three consecutive runs, ~20 s), `ruff check`
and `ruff format --check` clean, `tsc --noEmit` and `vite build` clean. The one pytest warning is
Starlette's own deprecation notice about `httpx` in its test client, not ours.

| File | Tests | What it proves |
|---|---:|---|
| `test_memory.py` | 14 | First night writes lore, a promise with kept/not-kept, a joke with count ≥ 2, a clash, stats and relationships, and **no free-text facts**; consolidating twice changes nothing; **budget zero still saves memories locally** and the mock pass is held, not skipped silently; **night 2 brings up night 1** within the cap and gap, in the keeper's voice, with no duplicate lore, comeback count 2, crashes 8, Dee Dee 2 shared nights (the M6 exit criterion); the opening greets with history only from night 2; first words that are a crash get a reaction; a stance clash is threaded, consistent with the voice bibles, once per topic and counted at consolidation; `memory.enabled: false` means zero references; **forget removes a memory from lists, the pool and a line already planned**, restore brings it back, hard delete is final, re-consolidation does not resurrect it; the last-night phrase; every persona has every memory trigger and every topic has a for/against pair; the API (list, filter, edit, 422 on empty, forget, restore, consolidate with 404/409 rules, forget-a-night, forget-all); transcript and scene events are persisted; night ordinals |
| `test_crash_recovery.py` | updated | Ending a session now also asserts the mock memory pass ran, was priced and ledgered under `role=memory provider=mock`, and that month spend grew by exactly that amount |
| `test_director.py` | updated | The beat-size assertions exempt `opening` and `stance` kinds the way they already exempted `bit`, because the opening beat deliberately has one voice more than a reaction and a clash is always two voices. The messages-per-minute cap itself is unchanged and still asserted |
| M1 to M5 suites | 135 | Unchanged in intent |

## 5. Live check (Linux, headless Chromium)

Fresh data dir, engine headless, two nights in the app: Start session, Play at 20x, End; Start
again, Play, read the Live, Memory and Cast screens.

- `docs/images/m6-live.png`: night 2 opening ("night 2 besties") and Tony's promise callback
  tagged "↺ remembers · night 1".
- `docs/images/m6-memory.png`: Memory screen after night 1: 1 night remembered, 21 memories
  across lore, promises, jokes, a clash and stats, with the "With you" and "Between them" panels.
- `docs/images/m6-cast.png`: Cast with "1 night attended" and "8 exchanges over 1 night".
- Headless two-night run (`python -m tools.run_scenario --nights 2 --speed 50`): night 1
  consolidated 7 lore, 2 promises, 8 jokes, 1 clash; night 2 spoke 4 memory lines (a promise at
  8 s into the night, a second promise, a lore callback, a joke) and stayed at 8 messages per
  minute at medium.
- Mock memory pass: about $0.003 of simulated spend per night, visible in the ledger as
  `memory / mock`, and in the session summary under `memory.model_pass`.
- No console errors, engine log clean. Idle CPU 0.3% of one core, RSS 57 MB. Consolidation of a
  13-minute night takes well under a second and runs once, at session end, so it costs nothing
  while you play.

## 6. Design decisions to review

- **Opening beat only for ordinary first words.** The first speech of a night with salience
  below 0.6 gets the greeting beat; a crash or a win as the first thing that happens gets the
  normal reaction. The greeting would feel wrong over a crash.
- **Clashes never fire on a crash or death.** They are allowed on speech, driving, questions,
  stories, menus, cops, wins, Spanish and greetings. Key moments stay about the moment.
- **Lore is rewritten per night, promises and jokes are merged.** Re-consolidating a night
  replaces its lore (keeping anything you forgot as forgotten) so an edit to the extractor is
  reflected; a promise about the same thing on a later night refreshes the row; a joke's count is
  recomputed across nights.
- **Held key moments are recorded.** When the pace cap holds a reaction to a key moment, the
  moment still gets its `moments` row so consolidation sees it. Before M6 it was lost.
- **The mock pass is priced.** It would have been easy to make the memory pass free in Phase 1.
  It is not, so the month and session budgets already include what the real pass will cost, and
  `test_crash_recovery.py` asserts it.

## 7. Limitations and notes for review

- **Rule-based extraction.** Promises, stories and lore phrases come from patterns and templates.
  The real `memory` role (Phase 2, through the same gateway call that is mocked now) is where
  phrasing and coverage improve; the write path and the rationing stay the same.
- **Opinions do not evolve.** A persona cannot yet change its mind because of what happened on
  stream, and clashes come from stimuli, not from one persona deciding to pick a fight. ADR 0002
  lists both as the next steps toward spontaneous audience-to-audience talk.
- **The scenario repeats.** Identical nights make the merge rules visible ("twice now") and hide
  how varied real lore would be. The headless `--nights` tool is for checking the plumbing, not the
  writing.
- **Timestamps at fast playback.** Unchanged from M4 and M5: at 20x the stream time runs ahead of
  the wall clock in the Sessions screen.
- **Windows and real OBS.** Still untested on your PC. Nothing in M6 is platform-specific; the new
  SQLite columns are added by the existing migration path on first launch.

## 8. What M7 will do

Creator coaching and the review screen: reaction scoring per moment (what landed, what died),
a post-session review built from the same transcript, moments and memories, pacing and
dead-air notes, and the first version of the "what the audience remembers about you" summary
that memory now makes possible. Still mock-only.
