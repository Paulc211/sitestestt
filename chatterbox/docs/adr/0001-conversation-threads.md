# ADR 0001: Conversation threads and the path to spontaneous audience-to-audience talk

Date: 2026-12-19. Status: accepted (M4). Scope: architecture only; the behaviour itself is a later
milestone.

## Requirement (from the M3 review)

CHATTERBOX must eventually support spontaneous audience-to-audience conversations, not only
reactions to the streamer and scripted bits: one viewer answers another; viewers disagree, joke,
tease and build on each other; a conversation develops over several messages without the streamer
starting it; viewers reference previous conversations and shared experiences; each participant
keeps its identity, opinions and conversational history.

## Decision

The Director (M4) is built so that this is a *content and policy* addition, not a redesign.

1. **Every message is a thread node.** `chat_messages` rows and `chat.message` events carry `id`,
   `beat_id`, `reply_to` (the message id being answered) and `addressed_to` (a persona id or
   `streamer`). Scripted bits already use them: each step answers the previous step. The UI shows
   `↳ @handle`. Nothing about the schema or the event shape changes when replies become spontaneous.
2. **A persona's message is a stimulus.** The Director plans beats from `Stimulus` objects of kind
   `speech`, `scene`, `silence` and `chat`. After every message the ChatService calls
   `Director.observe_chat(message)`, which plans through `plan_reply`. Today that policy is
   "listen, remember, do not reply". A reply policy drops in there and produces an ordinary `Beat`
   with `reply_to` set, performed by the same code path as everything else.
3. **The room remembers per persona.** `RoomState.personas[pid]` holds last spoke, message count,
   last message id, the persona's recent messages and who has been addressing it. This is the
   in-session conversational history a reply policy reads from; the database holds the cross-session
   history for M6 memory.
4. **Pacing applies to everyone.** The pace cap counts every step, whoever it answers. A reply policy
   cannot create runaway persona-to-persona loops without the cap stopping it; a thread-depth limit
   belongs in the policy as a second guard.
5. **Relationships are already data.** Each voice bible lists `relationships` (ally, rival, teases,
   respects, ignores, crush, protective, regular) with a note. The reply policy's "who answers whom,
   and how" starts from that table; nothing new to model.
6. **Pre-planned text stays optional.** `BeatStep.pick` may carry text decided at planning time
   (bits, callbacks) or be left empty so the performer picks from the bank with the right context
   (`other` = the addressee's handle). Phase 2 model-generated replies arrive the same way, with the
   thread as context.

## What is still missing (deliberately)

- **Content.** Reply lines written for persona pairs and stances (agree, disagree, tease, build
  on, correct), or a model prompt with the thread as context. The banks have `{other}` and
  `{said}` slots and relationship notes, but no reply-to-persona trigger family yet.
- **Policy.** When a persona replies to another: relationship weight, topic interest, how many
  turns a thread may run, how quiet the streamer must be, how heat and language mix shape it.
- **Cross-session references.** M6 memory: threads persisted with ids make "remember when Tony said
  ..." possible; retrieval is M6 work.
- **Opinions that persist.** A persona's stance on recurring topics (per-persona `facts` rows,
  already in the schema) so disagreements are consistent from one session to the next.

## Consequences

- M4 adds three nullable columns and a no-op policy method; M3 personas, banks and the BanterEngine
  are unchanged.
- The pacing tests of M4 cover any future reply policy automatically, because they measure
  messages per minute at the room level.
- Gameplay visual perception stays a separate milestone. Scene events come from the scripted
  scenario now and from a vision adapter later; the microphone classifier never pretends to be
  vision.
