# 12. Phase 2 decision: real chat model and speech-to-text

Status: **decision document, nothing activated.** Written 2026-12-20 after the Windows validation
(`docs/11-windows-validation.md`). No API key exists in the project, no account has been created,
no model has been downloaded, and `config/config.yaml` still routes every role to the mock
providers. This document exists so the user can choose. Only after that choice does an M8 milestone
switch anything on, and the switch itself is a config change the user can revert.

Companion script: `tools/phase2_costs.py` prints every table in section 4 from the prices in
`tools/cost_model.py` and the pace measured on the user's PC. Electricity is always a separate
column and is never part of the $2 per session or $25 per month budget.

---

## 1. Why we are here

The validation proved the plumbing. The engine ran at 0 to 1% CPU and about 60 MB beside OBS, the
overlay survived scene switches and an engine restart, the budget gate and token check worked, and a
typed line about crashing into a tunnel was correctly classified as a `crash` stimulus and answered
by the crash-reaction lines of two personas.

The user's verdict on that exchange: the room "doesn't really react like regular people, they're
just saying random shit." That verdict is correct and it is not a bug. The mock provider cannot read
the line. It returns a line from each persona's bank that matches the *category* of what happened
(crash, greeting, silence), never the *content* (the tunnel, the "cursed controller", the fact that
it happened again). Every Phase 1 system that makes the room feel alive, memory recall, callbacks,
stances, coaching, is fed by lines that were written months before the stream. That is the ceiling
of Phase 1, by design, and the reason Phase 1 cost $0.00.

What a real language model changes: each reply is written at that moment from the persona's voice
bible, the last minute of transcript, the last few chat messages, the scene state and the retrieved
memories. DeeDee can answer "is this controller cursed" with a joke about the controller. GhostOfTony
can remember that the same tunnel ended the last stream. Two personas can disagree about whose
fault it was. That is the difference the user noticed, and no amount of mock work closes it.

---

## 2. What is being decided

Three choices, and they are independent:

1. **Chat model**: which model writes the personas' lines, and how calls are shaped.
2. **Speech-to-text**: how the microphone becomes text (the Windows offline recognizer was proven
   unusable: "hello" at 0.47 confidence and most phrases dropped).
3. **Memory consolidation and coaching model**: the end-of-session passes that today use heuristics
   and the mock coaching pass.

Not being decided now: **gameplay vision**. It stays a future milestone. Note for later: the game
reaches the PC as an Elgato HD60 X capture feed from a PS5, so vision will look at the OBS capture
feed, not a PC game window.

---

## 3. The options

### 3.1 Chat model

| Option | What it is | Quality for this job | Setup on the PC | Resource cost on the PC |
|---|---|---|---|---|
| **Claude Haiku 5.5** (API) | Anthropic's small model, $0.10 in / $0.50 out per million tokens, cache reads $0.01 | Good at short in-character lines, follows a voice bible, decent Spanish and Spanglish, fast (about 1 to 2 s per reply). Weakest at subtle humor and long-running bits. | Anthropic Console account (prepaid credits) and the `anthropic` Python package (a few MB) | None: calls leave the PC |
| **Claude Sonnet 5.5** (API) | Anthropic's mid model, $2 in / $10 out, cache reads $0.10 | Clearly better humor, timing and persona consistency; the model you would want for key moments and for the coaching pass. | Same account | None |
| **Claude Opus 5.5** (API) | $4 in / $20 out | Best writing, but 20x Haiku's price. Per-message chat on Opus breaks the $2 session cap (section 4). Useful at most for the once-per-session coaching pass. | Same account | None |
| **Mixed Haiku + Sonnet** (API) | Haiku for ordinary beats, Sonnet for key moments. **This is what the existing `chat.default` / `chat.keymoment` roles and `routing.keymoment_share: 0.20` were built for.** | Haiku pace with Sonnet on the moments that matter (crash streaks, clutch wins, callbacks, the opening). | Same account | None |
| **OpenAI GPT-5.4 mini / nano** (API) | $0.75 / $4.50 and $0.20 / $1.25 per million | Comparable tier to Haiku/Sonnet. Mini costs 8x Haiku for a similar role; nano is cheap but weaker in Spanish slang in our experience of this model class. Would need a second provider adapter and a second account. | OpenAI account and key | None |
| **Google Gemini 3.5 Flash-Lite** (API) | Published prices conflict between $0.15 / $1.25 and $0.30 / $2.50; the model table in `tools/cost_model.py` keeps the higher figure | Cheap and fast; good Spanish. Same second-adapter cost. | Google AI Studio key | None |
| **Local 8B model** (Ollama + Qwen3 8B or Llama 3.1 8B, Q4 quantization) | Runs on the RTX 3060. $0 per call. | Noticeably weaker than Haiku at staying in voice, at Spanglish slang, and at humor; tends to repeat itself and break character over a 2 h session. Acceptable for a "free tier" fallback, not for the room the user described. | Ollama installer plus a 5 to 6.5 GB model download (**needs the user's approval; see 7**) | 5 to 7 GB of VRAM while loaded, 100 to 170 W of GPU draw during generation, 4 to 10 s per reply once the 9,000-token persona prefix is re-read (Ollama only reuses the prompt cache when the prefix is byte-identical). The GPU is free because GTA runs on the PS5, but OBS's NVENC encoder shares the card; encode lag under load has to be measured. |

What does not change with any of these: the Director still decides *when* someone talks and *who*,
the pace caps still hold, the budget gate still refuses calls past $2 / $25, and a provider failure
or refusal still falls back to the bank line, so the room never goes silent because of the API.

### 3.2 Call shape: per message or per beat

Today `engine/chat/service.py` makes one gateway call per chat message (50 calls for the
50-message validation night). Two reasons to change that in M8:

- **Natural conversation.** The user's standing priority is natural talk over message count. One
  call per *beat* lets the model write the whole exchange: "Chuy reacts, DeeDee piles on, Tony
  disagrees", as one coherent moment with real back-and-forth, instead of three independent calls
  that cannot see each other. This is also the first concrete step toward persona-to-persona talk
  that is not scripted.
- **Cost.** Fewer, slightly larger calls are cheaper (section 4), and the 9,000-token persona prefix
  is read from cache once per beat instead of once per message.

The Director already produces beats (`Beat` with 1 to 3 planned speakers), so this is a change in
`ChatService`, not in the Director. Structured output (a JSON list of `{persona, text}`) keeps the
parse safe.

### 3.3 Speech-to-text

| Option | What it is | Quality for Spanglish mic speech | Setup | PC resources |
|---|---|---|---|---|
| **Local faster-whisper** (`large-v3-turbo`, CTranslate2) | Whisper running on the RTX 3060, $0 per minute | Good English and Spanish, handles code-switching reasonably, strong on casual speech. About 1 to 3 s behind the speaker in chunked mode. | `faster-whisper` package plus a **1.6 GB model download (needs approval)**; the smaller `small` model is about 460 MB with worse Spanish | About 1.5 to 2.5 GB VRAM, GPU busy only while you speak. Fits beside an 8B model only on a 12 GB card. |
| **OpenAI gpt-transcribe** (chunked, VAD-gated) | $0.0045 per audio minute (third-party figure, re-verify) | Good; same code-switching caveats as Whisper | OpenAI account, second adapter | None |
| **Deepgram Nova-3 multilingual, streaming** | $0.0058 per minute promotional, $0.0092 regular, billed for the whole stream, not just speech | Built for live code-switching; lowest latency of the three | Deepgram account | None |
| **Windows offline recognizer** (tested) | Free, already wired through `tools/windows/mic_bridge.ps1` | Unusable: most phrases dropped, "hello" at 0.47 | Nothing | Negligible |

### 3.4 Memory consolidation and coaching

Once per session hour, about 28,000 input tokens and 2,300 output tokens. On Sonnet 5.5 that is
about $0.08 per session hour; on Haiku about $0.004. Sonnet is recommended here because the user's
coaching priority (understanding humor, sarcasm, timing and delivery, not keyword counts) is
exactly where Haiku is weakest, and the pass runs once, not 200 times.

---

## 4. Cost against the budget

All numbers from `tools/phase2_costs.py`. Workload: the pace **measured** during validation,
3.75 messages per minute (225 per hour), a 9,000-token cached persona prefix, 1,800 fresh input
tokens and 300 output tokens per beat (or 1,200 / 100 per message), low effort, 120 beats per hour.
Worst-case month: a 2-hour session every day (60 hours). The user's usual month will be lower.

### What one call costs

| Model | Per-message call | Per-beat call |
|---|---|---|
| Claude Haiku 5.5 | $0.00026 | $0.00042 |
| Claude Sonnet 5.5 | $0.00430 | $0.00750 |
| Claude Opus 5.5 | $0.00860 | $0.01500 |
| GPT-5.4 mini | $0.00202 | $0.00337 |
| GPT-5.4 nano | $0.00055 | $0.00092 |
| Gemini 3.5 Flash-Lite | $0.00088 | $0.00156 |

### Chat options, API spend only

| Option | Per hour | Per 2 h session | Per month, 60 h | Under $2 / $25? | Electricity (separate) |
|---|---|---|---|---|---|
| 1. Haiku 5.5 only, per message | $0.06 | $0.12 | $3.65 | yes | none |
| 2. Haiku 5.5 only, per beat | $0.05 | $0.11 | $3.16 | yes | none |
| 3. Haiku 80% + Sonnet 20% key moments, per beat | $0.27 | $0.54 | $16.05 | yes | none |
| 4. Option 3 + Sonnet memory and coaching | $0.35 | $0.69 | $20.79 | yes | none |
| 5. Sonnet 5.5 only, per beat | $0.94 | $1.89 | $56.70 | session only | none |
| 6. Opus 5.5 only, per beat | $1.89 | $3.78 | $113.40 | **no** | none |
| 7. GPT-5.4 mini, per beat | $0.42 | $0.84 | $25.11 | session only | none |
| 8. GPT-5.4 nano, per beat | $0.11 | $0.23 | $6.80 | yes | none |
| 9. Gemini 3.5 Flash-Lite, per beat (price unconfirmed) | $0.19 | $0.39 | $11.56 | yes | none |
| 10. Local 8B model (Ollama), per beat | $0.00 | $0.00 | $0.00 | yes | about $0.05 / session |

### Speech-to-text, per 2 h session

| Option | Per hour | Per 2 h session | Per month, 60 h | Electricity (separate) |
|---|---|---|---|---|
| Windows offline recognizer (tested, unusable) | $0.00 | $0.00 | $0.00 | none |
| Local faster-whisper on the RTX 3060 | $0.00 | $0.00 | $0.00 | about $0.05 / session |
| OpenAI gpt-transcribe, chunked | $0.16 | $0.32 | $9.45 | none |
| Deepgram Nova-3 multilingual, streaming, promo | $0.35 | $0.70 | $20.88 | none |
| Deepgram Nova-3 multilingual, streaming, regular | $0.55 | $1.10 | $33.12 | none |

Reading the tables:

- **Haiku alone is almost free** at this pace. The whole month fits in the price of a coffee.
- **The Sonnet share is the whole cost.** Moving `routing.keymoment_share` from 0.20 to 0.10 roughly
  halves option 3. The dial already exists in config and the Budget screen shows the effect.
- **Sonnet-only or Opus-only chat is out.** Sonnet-only fits a single session but not the month;
  Opus breaks the session cap. Opus stays an option for the once-a-session coaching pass only.
- **Streaming STT is expensive relative to chat.** Deepgram at the regular rate costs twice as much
  as the entire recommended chat stack, because it bills for every minute the mic is open, not just
  speech. Local Whisper is the only STT that costs nothing per session.
- **The budget gate already enforces all of this.** With real providers the ledger entries stop
  being `simulated` and the $2 / $25 caps become real refusals, with the bank-line fallback behind
  them.

---

## 5. Recommendation

**Chat: option 4.** Claude Haiku 5.5 for ordinary beats, Claude Sonnet 5.5 for key moments at the
existing 20% share (tunable down to 10% if the first month runs hot), Sonnet for the end-of-session
memory and coaching pass. Calls shaped per beat with structured output, low effort, prompt caching
on the persona prefix. Estimated $0.69 per 2-hour session and $20.79 in the worst-case 60-hour
month, inside both caps with the gate as a hard stop.

Why not the local model as the main voice: the user's complaint was about quality, and an 8B model
is a step up from the bank lines but a clear step down from Haiku in exactly the places that matter
here (voice consistency, Spanglish, humor). It also puts 5 to 7 GB and a busy GPU next to OBS's
encoder, which has to be measured before it is trusted on stream. It remains the right **offline
fallback and free tier** to add later, behind the same gateway, once the download is approved.

Why not OpenAI or Google: comparable quality per dollar at best, a second account and adapter to
maintain, and the project's roles, pricing table and cache assumptions are already shaped around
one vendor. The gateway keeps the door open; nothing in the recommendation closes it.

**Speech-to-text: local faster-whisper**, `large-v3-turbo`, after the user approves a 1.6 GB
download. $0 per session, good Spanglish, and the GPU is otherwise idle because the game runs on
the PS5. If the download is not wanted, OpenAI gpt-transcribe at about $0.32 per session is the
cheap API path and still fits; Deepgram only if latency on stream turns out to matter more than
its $0.70 to $1.10 per session.

**Electricity (separate, never budgeted):** about $0.05 per 2-hour session for GPU speech-to-text,
about $0.05 more if a local chat model is added. Reported in its own column and in the Budget
screen's electricity line, never in the ledger.

---

## 6. Before any money moves: a free rehearsal

M8 should start with a mode that spends nothing:

1. **Prompt assembly in dry-run.** Build the real prompts (voice bibles, transcript window, chat
   window, scene, memories) for a replayed scripted night and write them to the data directory for
   the user to read. Nothing is sent.
2. **Token counting.** Anthropic's `count_tokens` endpoint measures a prompt without generating.
   It needs an account and key but, per Anthropic's documentation, is not billed per token (it is
   rate-limited). It replaces every estimate in section 4 with measured sizes before the first paid
   call. If that turns out to cost anything at all, the step is skipped and the estimates stand.
3. **A priced replay.** Replay `gta_session` (50 messages, 13 min) on option 4 at real speed:
   roughly 30 beats, about $0.06. Then `rough_night`. The user reads both transcripts next to the
   mock ones and answers the only question that matters: do they react like people now?
4. **A capped first live session** with the session cap lowered to $1.00 for the night.

Total evaluation spend before a decision to continue: well under $1. Hard ceiling for the whole
M8 trial, if approved: $5.

---

## 7. What needs the user's explicit approval

Nothing below happens until the user says so, item by item.

| Step | Why it is needed | Cost | Who does it |
|---|---|---|---|
| Create an Anthropic Console account and add a small prepaid credit | The API is prepaid; no credit, no calls. The minimum top-up is shown at signup. | The credit itself ($5 covers the whole trial) | User, in a browser |
| Authenticate the PC | Either `ant auth login` (browser sign-in, stores a profile on the PC, no key to copy) or an API key placed in the data directory outside the repo | $0 | User; the key or profile never enters git or chat |
| Download `faster-whisper` `large-v3-turbo` | Local STT | 1.6 GB download, $0 | setup script, only with `-WithWhisper` or similar opt-in |
| (Optional, later) Install Ollama and an 8B model | Free offline fallback | 5 to 6.5 GB download, $0 | opt-in flag, separate approval |
| Flip `providers.mode` from `mock` to `real` in config | The actual switch; reversible | the spend above | User, after the rehearsal |

Also needed from the PC, no approval required, one command in PowerShell (VRAM decides whether
Whisper and a local model can share the card):

```powershell
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
```

Data handling, to be read by the user before the switch: with real providers the microphone
transcript, the chat log excerpts and the memory snippets in each prompt leave the PC and go to the
provider. Anthropic's API terms state that API inputs are not used to train models and are retained
for a limited period; the current terms should be read at signup, not taken from this document.

---

## 8. What M8 would build (only after approval)

- `engine/providers/anthropic.py`: a real provider behind the existing `ProviderGateway`, using the
  official `anthropic` SDK, adaptive thinking at low effort, prompt caching on the persona prefix,
  real `Usage` with `simulated=False`, and the existing fallback to bank lines on error, refusal or
  budget refusal. Haiku 5.5 has no server-side refusal fallback, so the bank-line fallback is the
  fallback.
- `engine/chat/prompt.py`: prompt assembly from voice bibles, house rules, transcript and chat
  windows, scene state and recalled memories, with a dry-run writer.
- Per-beat generation in `ChatService` with structured output, replacing the per-message call.
- `providers.mode: mock | real` in config with a hot-reloadable kill switch; `real` refuses to
  start without credentials and prints what is missing.
- Budget screen: real spend separated from simulated, electricity still its own line.
- `tools/windows/setup.ps1 -WithWhisper` (download, opt-in) and a `mic_bridge` path that uses it.
- Tests: all of the above against a fake SDK client (no network, no key), plus the existing 165.
- Docs: ADR 0004 (real provider boundary), `docs/13-m8-report.md`, README.

Explicitly not in M8: gameplay vision, Ollama as a default, any second vendor, any change to the
pace caps or to the Director's decisions about who speaks.

---

## 9. Prices and sources

Prices are USD list prices as of 2026-12-20, re-checked for this document against the vendors'
pricing pages and, where the official page could not be read in full, against several third-party
trackers that agree with each other. Items marked unconfirmed disagree between sources.

| Item | Price used | Status |
|---|---|---|
| Claude Haiku 5.5 | $0.10 in / $0.50 out / $0.01 cache read / $0.125 cache write per million; prompts over 100K tokens cost 5x | confirmed |
| Claude Sonnet 5.5 | $2 / $10 / $0.10 / $2.50 | confirmed (some trackers still show the older $0.20 cache read) |
| Claude Opus 5.5 | $4 / $20 / $0.20 / $5 | confirmed |
| GPT-5.4 mini, nano | $0.75 / $4.50 and $0.20 / $1.25 | confirmed by several trackers; official page not read in full |
| Gemini 3.5 Flash-Lite | $0.30 / $2.50 used; Google's own pages also show $0.15 / $1.25, some rates rise 2027-01-01 | **unconfirmed** |
| Deepgram Nova-3 multilingual streaming | $0.0092 per minute regular, $0.0058 promotional | confirmed |
| OpenAI gpt-transcribe | $0.0045 per minute | third-party figure only |
| faster-whisper large-v3-turbo | model file about 1.6 GB, 1.5 to 2.5 GB VRAM | model size confirmed; speed on an RTX 3060 under Windows is unmeasured (sources range from 3x to 8x real time) |
| Ollama 8B Q4 models | 4.9 GB (Llama 3.1 8B) to 6.5 GB (Qwen3 8B); 40 to 65 tokens per second on an RTX 3060 12 GB | one measured source, the rest estimates |
| Electricity | $0.025 per hour of GPU inference (about 150 W at $0.17/kWh) | estimate; separate from every budget |

Sources: Anthropic pricing (platform.claude.com/docs/en/about-claude/pricing), OpenAI model pages
(developers.openai.com), Google AI pricing (ai.google.dev/pricing) and Vertex pricing, Deepgram
pricing (deepgram.com/pricing), SYSTRAN faster-whisper README and the `deepdml` CTranslate2 model
card on Hugging Face, Ollama documentation, plus the trackers named in the session log.
