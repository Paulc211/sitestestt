# M7 report: review and coaching

Date: 2026-12-20. Status: complete, awaiting review. Phase 1 rules held: mock providers only, no API
keys, no paid calls, no real provider requests, no model downloads, nothing purchased. The one
gateway call the review makes is to the **mock** provider and is labelled as such wherever it shows.

## 1. What is real and what is mocked

| Real and usable now | Mocked, and labelled as such |
|---|---|
| **The review** is built from the stored log when a session ends (after memory consolidation), stored per session, rebuilt on demand, and available "so far" for a live session | **The coaching model pass.** After the local review, one call on the `coaching` role goes through the budget gate with the findings. The mock echoes them back; **nothing from it is shown**. It is priced like Sonnet, ledgered as `coaching / mock`, and reported in the review footer with its simulated cost |
| **What worked**: the best exchanges of the night, quoted, with why they worked (voices, reply chains, personas talking to each other, a memory, a bit, a clash, speed, a key moment) | **Rule-based detection.** A question is a question mark or the classifier's call; a story is found by markers; "away" needs "brb" or a close cousin; a bid is a question, a story, Spanish or talking to chat. Phase 2's model pass is where this loosens |
| **What fell flat**: your bids that got no reply and why (room at its cap, a crash cut it off, nobody bit); questions you talked over; how long you were away against what you said; nudges you never answered; dead air while you were there vs while away; the same game event repeated until the room thinned; bits that never developed | **Scores move with the room's randomness.** The flat spots are deterministic from what you did; the entertaining number depends on what the room happened to do (which clash fired, which memory came up). Two playbacks of the same scenario differed by about ten points. The screen says how the number is measured |
| **When it felt like a conversation**: the share of lines in exchanges where someone replied to someone or you answered the room, stacked takes, how often the room asked you something and you answered, Spanish answered in Spanish, the best and flattest stretches quoted | |
| **Who worked together**: pairs by replies, shared exchanges and what they argued about; who never crossed paths; per persona share of voice, exchanges led, memories brought back, a one-line note | |
| **Next stream**: at most five tips, each only when the night gives a reason, each with the timestamps that earned it, never asking for more messages | |
| **Trend** against the last five reviewed nights; **moments** now carry a real reaction score (the M5 placeholder is closed); the markdown export for notes | |

## 2. What M7 delivers, against the brief

The brief: not how many messages happened, but what made the room entertaining, what fell flat,
when conversations felt natural, which personas worked together, and what to do differently.
`docs/adr/0003-review-and-coaching.md` is the design. The short version:

- **The unit is the exchange, not the message.** One Director beat plus its replies, attributed to
  what started it (you, the game, or the audience on its own) and scored on voices, reply chains,
  personas talking to each other, speed, texture, key moments, with a penalty for the third
  reaction in a row to the same thing. Message counts appear nowhere as a score.
- **Every finding points at a moment.** "0:38 you said 'ok so I was at my cousin's thing last
  night' and got nothing: the room was already at its cap (8/min at medium)". "6:22 'brb two
  minutes': gone 5:18, 3 min over what you said". "0:20 you asked 'chat what car should I take
  tonight?' and kept talking 5 s later". You can scrub the Sessions log to each one.
- **Natural is a share, not a count.** A louder night is not a more natural one. Stacked takes
  (two or more one-liners at you with nobody picking up anybody) are counted against it, and the
  best and flattest two-minute stretches are quoted so the number is checkable.
- **Chemistry from the threads.** Tony and Marcus on the Sultan, Chuy and Marcus building a bit
  four replies deep, Dee Dee and Tony never crossing paths: all from `reply_to`, `addressed_to` and
  shared exchanges, with the score of what they were in together.
- **Tips with evidence, few, in priority order.** Wait after a question; come back when you said
  you would; your best lines hit a full room; finish the bid before the next corner; do not wait
  for the game to make the room; Spanish or stories work for you; after the second crash change
  something; they heard what you promised; fill the quiet; start things they can argue about; give
  a quiet persona something. Each rule fires only when the night earns it.
- **A second scenario for contrast.** `scenarios/rough_night.json` is built to fall flat: a
  question talked over at 0:20, five crashes with no narration, a story told with the car moving,
  a 100 s quiet stretch with no warning, a four-minute one, and a nudge from the room never
  answered. The review tells it apart from the normal night and the trend panel shows the deltas.
- **Memory shows up in the review.** "What they will remember" lists what the night left in the
  audience's memory, with promises marked kept or not, and a broken promise becomes a tip. A
  memory callback counts as texture in an exchange, so the second night's review can say "a memory
  from another night" against the exchange that carried it.

## 3. Files added or changed

| File | Why |
|---|---|
| `docs/adr/0003-review-and-coaching.md` | The design decision and its alternatives |
| `engine/coach/review.py` | Session data on a session-relative clock, exchanges, attribution, scoring, drivers, timeline, highlights, flat spots, natural stretches, chemistry, scorecard, verdict |
| `engine/coach/tips.py` | The tip rules and the markdown export |
| `engine/coach/service.py` | Build, store, serve; moment reaction scores; trend; the mock coaching pass |
| `engine/memory/schema.sql`, `store.py` | `reviews` table; `chat_messages.kind` and `memory_id` (migration) so the review can tell a callback or a clash from a plain reaction |
| `engine/chat/service.py` | Persists the kind of each line and the memory it carried; a stance reply now answers the opposing stance only (M6 bug the review exposed: when the first stance voice said nothing, the reply threaded to the lead-in line) |
| `engine/settings/config.py`, `config/config.yaml` | `coach:` section |
| `engine/app.py` | Coach wiring; review after consolidation on session end; `review.ready` / `review.failed` events; `/api/review*` routes |
| `scenarios/rough_night.json` | The contrast scenario |
| `ui/src/screens/Review.tsx`, `App.tsx`, `app/ws.ts` | The Review screen (scorecard, drivers and timeline, worked, flat, conversation, chemistry, next stream, remembers, trend, how it is measured), nav, refresh on review events |
| `tools/run_scenario.py` | `--review` prints the markdown review of each night; the tool now passes the config snapshot at session start as the app does |
| `tests/sim.py` | Passes the config snapshot at session start as the app does (the review reads the pace cap and mutes from it) |
| `tests/test_coach.py`, `tests/test_crash_recovery.py`, `tests/test_scenario.py` | New suite; the recovery test expects the coaching pass in the month's spend; the scenario list has two entries |

## 4. Test results

Full suite: **163 passed, 0 failed, 0 skipped** (three consecutive runs, ~22 s), `ruff check`
and `ruff format --check` clean, `tsc --noEmit` and `vite build` clean. The one pytest warning is
Starlette's own deprecation notice about `httpx` in its test client.

| File | Tests | What it proves |
|---|---:|---|
| `test_coach.py` | 12 | The review is built at session end, stored, deterministic on rebuild, and the coaching pass is one mock call priced and ledgered with nothing shown from it; **budget zero still produces the full review** with the pass skipped and said so; the review can be turned off and built later on demand; **the normal night is explained**: drivers add up, highlights are quoted and spread over the night, the away stretch is measured against "two minutes", the cousin story is a missed bid because the room was at its cap, no question was talked over, tips are few, evidenced, and never ask for volume, the broken Lester promise becomes a tip; **the rough night is told apart**: lower entertaining and natural scores, more flat spots, the 0:20 question talked over with a 5 s gap, crashes in a row, dead air while present with no "brb", an unanswered nudge, "Wait after a question" first, and a trend delta against the good night; conversation is measured from threads (every conversational exchange has a chain, a cross-reply or your answer; a clash is always conversational); chemistry covers every persona, a muted one reads "muted all night", pairs are sorted by strength and a clash shows as a pair that argued; moments get a real reaction score; a live session gets a "so far" review that is not stored; chat rows record `kind` and `memory_id`; the API (latest, by id, markdown, 404, rebuild needs the token, trend); the `coach` config validates |
| `test_crash_recovery.py` | updated | Month spend after a session end now includes both mock passes (memory and coaching), each visible in the ledger |
| `test_scenario.py` | updated | Two scenarios are listed |
| M1 to M6 suites | 149 | Unchanged in intent |

## 5. Live check (Linux, headless Chromium)

Fresh data dir, engine headless, two nights through the API at 50x: `gta_session` then
`rough_night`, then the Review screen.

- `docs/images/m7-review.png`: the rough night. Verdict, scorecard (46/100, 19% conversation, 5
  of 5 bids with one talked over, 418 s of dead air in five stretches), who made the room with the
  per-minute timeline, what worked (a Sultan clash at 0:27, the crash streak, a memory callback,
  a bit four replies deep), what fell flat (the 0:20 question talked over, an unanswered bit at
  10:25, five crashes in a row, five dead-air stretches).
- `docs/images/m7-review-2.png`: the rest of the page: conversation stretches, who worked
  together with per-persona notes, next stream (four tips with timestamps), what they will
  remember, and the comparison with night 1.
- Both nights' reviews were built at session end; the ledger shows `memory / mock` and
  `coaching / mock` settled rows for each; simulated spend for the whole check $0.013.
- No console errors, engine log clean. Idle CPU 0.1% of one core measured over ten seconds with
  two reviewed sessions in the store, RSS 58 MB. A review of a 13-minute night builds in well under
  a second and runs once, at session end.

## 6. Design decisions to review

- **Callbacks are not nudges.** The first live check listed "the room started something and you
  did not answer" for callbacks that merely quoted you back. Only nudges after quiet, bits and
  memories brought up into silence count now.
- **Repetition only for game events.** You talking three times in a row is a stream, not a rut;
  the rule fires for crashes, deaths, chases and the like, when the room thinned by the end.
- **"Picked up" means attributed.** A crash reaction that lands in the window after your story is
  the crash's, not the story's; the story still reads as missed, with "a crash 3 s later took the
  room's attention" as the reason.
- **The entertaining number is 60% average, 40% peaks.** Average alone made a good night read as
  33/100 because most exchanges are single lines by design. The screen states the formula.
- **The coaching pass is priced, like the memory pass.** The budget already carries what the real
  pass will cost; `test_crash_recovery.py` asserts both.
- **The review runs after memory.** So "what they will remember" and the promise tip are in it.
  Ending a session now does three things in order: summary, memory, review.

## 7. Limitations and notes for review

- **Heuristics, stated as such.** No model read the lines; a joke that landed by tone is invisible
  to the review unless it produced replies. The measured core stays when the real coaching role
  arrives in Phase 2; the prose gets better.
- **Scores vary with the room.** Same scenario, two playbacks, about ten points apart on the
  entertaining number. The flat spots, the away stretch, the talked-over questions and the dead
  air are deterministic from your own transcript.
- **The scenario repeats.** Night two's review of the same script merges its lore and references
  night one; a real stream will not look like that.
- **Timestamps at fast playback.** Unchanged from M4 to M6; the review uses stream time, so its
  timestamps match the scenario at any speed.
- **Windows and real OBS.** Still untested on your PC. Nothing in M7 is platform-specific; the new
  columns and table arrive through the existing migration path.

## 8. Where this leaves Phase 1

M1 plumbing, M2 budgets and providers, M3 personas, M4 Director and pacing, M5 sessions and
overlay, M6 social memory, M7 review and coaching: the Phase 1 plan is built, on mock providers
throughout, with 163 tests. What remains before any real provider is turned on is on your side of
the keyboard: the Windows run, the OBS Browser Source test, and a real night with the mic typed in
the Say box so the review has your own words to read. The four long-term qualities from the M6
approval (personas that start things, opinions that evolve, viewers in the memory, conversation
over volume) are the next design work; ADR 0003 notes that the exchange record is what a Director
policy for spontaneous talk can learn from.
