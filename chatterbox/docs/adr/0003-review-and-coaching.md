# ADR 0003: the post-session review scores exchanges, not messages

Date: 2026-12-20. Status: accepted (M7).

## Context

The brief for M7: creator coaching that is genuinely useful. Not how many messages happened or
how many reactions were generated, but what made the room entertaining, what fell flat, when
conversations felt natural, which personas worked well together, and what to do differently next
stream. Phase 1 rules hold: mock providers only, so no model can read the night and write the
coaching; whatever the review says has to be measured.

The engine already stores everything a review needs: your transcript (M6), the chat log with its
threads (`reply_to`, `addressed_to`, M4), scene events, moments, memories, and from M7 the kind of
each line (`bank | callback | bit | joke | memory | stance | opening`) and the memory it brought up.

## Decision

**The unit of analysis is the exchange**: one Director beat plus whatever replied to it. Each
exchange is attributed to what started it (a scene event, something you said, or the audience on
its own) and scored 0..1 for how much of a room it made:

| Part | Weight | Measured as |
|---|---:|---|
| voices | 0.25 | distinct personas, saturating at three |
| chains | 0.25 | the longest reply chain, saturating at three deep |
| crossing | 0.15 | at least one line aimed at another persona, not at you |
| texture | 0.15 | a memory, a bit, a callback, a clash, or Spanish answered in Spanish |
| speed | 0.10 | first line within 6 s of its cause (half credit within 15 s) |
| key moment | 0.10 | the Director promoted the beat |
| repetition | ×0.75 | the third reaction in a row to the same game event within three minutes |

Everything else is derived from exchanges:

- **Drivers.** The share of lines by cause (you, the game, the audience) and the average score by
  cause and by trigger. This is what lets the review say "the game carried the room" or "your
  stories scored higher than the crashes".
- **Highlights.** The best exchanges spread over the night (at least 45 s apart), quoted, with a
  readable reason.
- **Flat spots.** A bid of yours (a question, a story, Spanish, talking to chat) with no exchange
  attributed to it within the window, with the reason measured: the room was at its cap, a game
  event cut it off, or nobody bit. A question followed by your own next line within 8 s (talked
  over). A stretch you announced ("brb two minutes") against how long it was. Something the room
  started on its own that you never answered. Dead air, split into while you were there and while
  you were away. Game events repeated until the room thinned out. Bits that never developed.
- **Natural conversation.** The share of lines in exchanges where someone replied to someone or
  you answered the room; the number of stacked takes (two or more one-liners at you, no thread);
  how often the room asked you something and you answered; your Spanish and whether it was
  answered in Spanish; the best and flattest two-minute stretches, quoted.
- **Chemistry.** Pairs ranked by replies between them, shared exchanges and the score of what
  they were in together, with the topics they argued about; pairs who never crossed paths; per
  persona, share of voice, exchanges led, average score of what they were in, memories brought
  back, and a one-line note (quiet, muted, led the night).
- **Tips.** Rules over the findings, each made only when the night gives a reason, each pointing
  at the moment that earned it, at most five, highest priority first. No tip asks for more
  messages.
- **Trend.** The same scorecard numbers for the previous five reviewed nights and the delta.

The review is a JSON document stored per session (`reviews` table, versioned; an older version is
rebuilt on read). A live session gets a "so far" review that is not stored. Moments get their
`reaction_score` from the exchange they caused, which closes the M5 placeholder.

**The coaching model pass is a mock.** After the local review, one call on the `coaching` role goes
through the ProviderGateway with the findings, is priced and ledgered like any other call, and in
Phase 1 returns the findings unchanged. Nothing from it is shown. The budget sees it, so the real
pass costs nothing new later; the review is complete whether or not the call is allowed.

## Alternatives considered

- **Count things.** Messages per minute, reactions per moment, lines per persona. Rejected by the
  brief, and it would reward the loud room the Director is built to avoid.
- **Score single messages.** A line has no context; the same line is a highlight in a chain and
  filler in a pile. The exchange carries the context.
- **Let the model write it (Phase 2 design).** The local review stays as the measured core; the
  model pass turns it into prose and can read the lines for things rules cannot (tone, a joke that
  landed). Measured findings are what make that prose checkable.
- **Reward "natural" by volume of threads.** The share of lines in conversation is a ratio by
  design: a louder night is not a more natural one.

## Consequences

- Every finding carries a timestamp and a quote, so the user can scrub the Sessions log to the
  moment and disagree with the review if they do.
- The heuristics are honest about being heuristics: the screen says how each number is measured,
  and the markdown export ends with the method and the mock status of the coaching pass.
- The exchange record (`cause`, `score`, `texture`, `conversational`) is also what a future
  Director policy for spontaneous persona-to-persona talk can learn from: which starts led to
  conversation and which to stacked takes (ADR 0001, ADR 0002).
- Rule-based extraction has edges: a question without a question mark is not a question; a story
  is found by markers; the away stretch needs "brb" or a close cousin. Phase 2's model pass is where
  these loosen; the review's structure does not change.
