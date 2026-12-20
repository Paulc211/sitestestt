# ADR 0002: Social memory

Date: 2026-12-19. Status: accepted (M6).

## Requirement (from the M5 review)

Memory must make the personas feel like they have been hanging out with the same community across
many streams: running jokes, past interactions, disagreements, personalities, and relationships
with each other and with the streamer. Not a database of random facts.

## Decision

Memory is organised around **what an audience would actually bring up**, and every memory is only
ever spoken through a persona's own voice.

1. **Five kinds of memory, all social.**
   - `lore`: an episode the room lived through, as a noun phrase a line can quote
     ("the three crashes on the same street in Vinewood", "the carne asada story", "the Elegy
     debate"). Carries who was there (`participants`) and the night it happened.
   - `promise`: something the streamer said he would do ("finish the Lester mission and not crash"),
     with whether the night delivered it.
   - `joke`: a running joke, as a *motif* with an all-time count ("the pole", 7 across 3 nights).
     Motifs are data (`config/personas/motifs.yaml`); counts come from what the streamer said.
   - `stance_clash`: two personas disagreeing on a topic, with the number of rounds so far.
   - `stat`: all-time counters the lines can cite (crashes, deaths, wins).
   Stances themselves are persona data (`opinions:` in each voice bible, with a side), so a
   disagreement is consistent on night one and night forty.

2. **Relationships are aggregates, not increments.** `relationships` rows hold the seed from the
   voice bibles (kind, note) plus `interactions`, `shared_nights`, `strength`, recomputed from the
   whole chat history at every consolidation. Persona↔streamer rows carry nights attended. The
   recompute makes consolidation idempotent.

3. **Consolidation is local first, model second.** At session end a deterministic pass reads the
   session's transcript, chat, moments and threads and writes the memories above. Then one call on
   the `memory` role goes through the ProviderGateway with the digest. In Phase 1 that provider is
   the mock: it costs simulated money, is ledgered, and returns the digest unchanged; nothing it
   says is written as a memory. If the budget refuses the call, the local memories are already
   saved. Phase 2 can let a model refine wording and find what the rules miss, behind the same
   interface.

4. **Recall is rationed.** A memory enters a beat only through `Recall`: not forgotten, not used in
   the last N minutes, at most `memory.max_references_per_session` per night, at least
   `memory.min_gap_s` between references, matched to the trigger (a crash recalls the pole motif
   or a past crash in the same place; a named car recalls a stance clash; silence recalls lore).
   The lore keepers (`interest: lore`) carry most of it; everyone can.

5. **Memory speaks in bank lines.** New triggers `lore`, `promise`, `joke`, `stance` and new slots
   (`lore`, `promise`, `joke`, `count`, `nights`, `last_night`, `stance`, `total_crashes`). A line
   whose slot cannot be filled is ineligible, so a first night says nothing about the past, and a
   forgotten memory can never be spoken.

6. **Forget removes everywhere.** Forgetting marks the row, drops it from Recall, and makes any
   already-planned step that carries it skip at perform time. A hard delete removes the row.

7. **Opening beat.** The first words of a night get a greeting beat; from night two it can carry
   the nights attended and last night's promise. This is the clearest place where "we have been
   here before" shows.

## Toward spontaneous audience-to-audience conversation (ADR 0001)

- Stance clashes are the first memory-driven persona-to-persona exchange: two voices, threaded
  with `reply_to` and `addressed_to`, planned by the Director within the pace cap. They are
  planned from stimuli, not from `plan_reply`, so the general reply policy is still open.
- `lore` with participants and `relationships` with counts give a future reply policy the material
  it needs: who argues with whom, about what, how often, and what the room remembers of it.

## Consequences

- One new table (`memories`), columns on `relationships`, `sessions` and `moments`, speech persisted
  to `transcript_segments`. The `facts` and `jokes` tables from M1 stay for compatibility; new code
  reads and writes `memories`.
- Consolidation cost is a handful of SQL queries and regexes; idle cost is unchanged.
- The mock memory pass is visibly a mock: the session summary says `memory_pass: mock`.
