# CHATTERBOX — API Cost Analysis & Cost-Control Design

**Date:** 2026-12-19 · **Status:** analysis only. Nothing purchased, no accounts created, no API calls made.
**Supersedes** section 6 of `01-discovery-and-plan.md`.

All numbers come from `tools/cost_model.py`. Change an assumption there and rerun it; the tables below are its output.

---

## 1. The short answer

- **The proposed default (H) costs about $0.35 per hour of play in API spend** (plus about $0.02/h of electricity, reported separately). That is ~$11/month at 1 h/day, ~$21 at 2 h/day, ~$42 at 4 h/day. Worst case (activity slider on high, 4 h/day) is ~$72/month, and the spending caps below stop it before it gets there.
- **Chat generation is the only line that matters.** Speech-to-text goes to zero with local Whisper. Vision on Haiku is 2 cents an hour. Memory is pennies. Everything else is noise.
- **The model you pick for chat sets the bill.** Running every chat message through Sonnet 5.5 is ~$0.89/hour, which turns a 4 h/day habit into $130/month. Running them through Haiku 5.5 is ~$0.05/hour but personalities get flatter. Routing 80% of beats to Haiku and the 20% that matter (big moments, persona-to-persona exchanges, direct questions to chat) to Sonnet keeps most of the quality at a quarter of the price. That split is a config value, not code, so we can tune it after listening to real sessions.
- **Fully local is possible but not recommended while gaming**: a local LLM and vision model compete with GTA for the GPU. Keep local for speech-to-text, voice activity detection, salience scoring, memory storage and retrieval, and all analytics math.

---

## 2. Published prices used (USD, December 2026)

**Verification (2026-12-19):** Anthropic, OpenAI, Google and Deepgram prices below were checked against the official pricing pages (`platform.claude.com/docs/en/about-claude/pricing`, `developers.openai.com/api/docs/pricing`, `aistudio.google.com/docs/pricing`, `deepgram.com/pricing`) and match the figures used in `cost_model.py`. Groq's page was not reachable from this session and its row stays **unverified**; it is not used by any proposed configuration. Where a provider shows a promotional and a regular rate, the model uses the regular rate.

| Service | Model | Price | Notes |
|---|---|---|---|
| Anthropic | Claude Haiku 5.5 | $0.10 in / $0.50 out per MTok; cache read $0.01, cache write $0.125 | Prices for prompts ≤100K tokens; ours are ~11K. |
| Anthropic | Claude Sonnet 5.5 | $2 in / $10 out; cache read $0.10, cache write $2.50 | |
| Anthropic | Claude Opus 5.5 | $4 in / $20 out; cache read $0.20, cache write $5 | |
| Anthropic | Web search tool | $10 per 1,000 searches, plus tokens | Opt-in only. |
| OpenAI | GPT-5.4 mini | $0.75 in / $4.50 out | Older GPT-5 mini ($0.25/$2) is reported deprecated. |
| OpenAI | GPT-5.4 nano | $0.20 in / $1.25 out | |
| OpenAI | gpt-transcribe | $0.0045 per audio minute | Chunked, billed on audio sent. |
| OpenAI | whisper-1 | $0.006 per audio minute | Reported shutting down Feb 2027. |
| Google | Gemini 3.5 Flash-Lite | $0.30 in / $2.50 out; cache read $0.03 plus $1/MTok-hour cache storage | Cache storage fee makes long-lived prefixes cost extra on Google. |
| Google | Gemini 3.8 Flash | $0.75 in / $3.75 out, reported rising to $1.50 / $7.50 on 2027-01-01 | Price increase announced. |
| Groq | Llama 3.3 70B | $0.59 in / $0.79 out | **Unverified** (third-party trackers). Text only; no caching discount. |
| Deepgram | Nova-3 multilingual streaming | $0.0092 per minute regular (~$0.55/h); $0.0058 current promo (~$0.35/h), Growth plan $0.0050 | Streaming bills the whole open connection. $200 free credit on sign-up (not used in Phase 1). |
| Local | faster-whisper, silero-vad, SQLite, Ollama | $0 API; ~$0.02/h electricity | Uses your GPU/CPU. |

Image tokens: an 800×450 frame costs roughly 460–500 input tokens on every vendor's current tokenizer. We never send full 1080p/1440p frames.

---

## 3. Workload assumptions (per hour of play)

| Assumption | Low | Medium (default) | High | Why |
|---|---|---|---|---|
| Persona generation calls ("beats") | 60 | 120 | 240 | One call per Director-approved beat. One beat yields 1–3 chat messages, so medium ≈ 3–5 messages/min, which already feels like a busy small chat. |
| Vision calls (after skipping unchanged frames) | 60 | 150 | 300 | Capture every 8–30 s; a perceptual-hash diff skips frames that didn't change (menus, idle). |
| Web searches (opt-in) | 0 | 1 | 3 | Only for specific, checkable references. |

Per persona call: **9,000 cached tokens** (all six voice bibles + house rules, one shared cached prefix per session), **1,800 fresh input tokens** (recent transcript, recent chat, scene state, retrieved memories, instructions), **250 output tokens** (messages + a little thinking at low effort). Cache prefix is rewritten about twice an hour (after >5 min idle).

Per vision call: 1,500 cached tokens (game screen guide + schema), ~460 image tokens + 150 text, 90 output tokens of structured scene state. The personas read the scene state, never the image, so adding personas does not add vision cost.

Memory and coaching: once per session, input scales with session length (~14K tokens per hour of transcript + chat + events, ×2 for the coaching pass), ~2,300 output tokens per hour of session. Retrieval during the session is local SQLite full-text search: free.

Speech: you talk ~58% of the time (≈35 min/h). Voice-activity gating means chunked APIs bill ~35 min; streaming APIs bill the full 60.

---

## 4. Results

## What one call costs

| Call type | Model | Tokens (cached / fresh / out) | Cost per call | Calls per hour (medium) |
|---|---|---|---|---|
| Persona beat | claude-haiku-5-5 | 9000 / 1800 / 250 | $0.0004 | 120 |
| Persona beat | claude-sonnet-5-5 | 9000 / 1800 / 250 | $0.0070 | 120 |
| Persona beat | claude-opus-5-5 | 9000 / 1800 / 250 | $0.0140 | 120 |
| Persona beat | gpt-5.4-mini | 9000 / 1800 / 250 | $0.0032 | 120 |
| Persona beat | gemini-3.5-flash-lite | 9000 / 1800 / 250 | $0.0014 | 120 |
| Vision frame | claude-haiku-5-5 | 1500 / 150+460 img / 90 | $0.0001 | 150 |
| Vision frame | gpt-5.4-nano | 1500 / 150+500 img / 90 | $0.0003 | 150 |
| Vision frame | gemini-3.5-flash-lite | 1500 / 150+500 img / 90 | $0.0005 | 150 |
| Memory + coaching, per session hour | claude-haiku-5-5 | 0 / 28000 / 2300 | $0.0040 | 1 |
| Memory + coaching, per session hour | claude-sonnet-5-5 | 0 / 28000 / 2300 | $0.0790 | 1 |
| Memory + coaching, per session hour | claude-opus-5-5 | 0 / 28000 / 2300 | $0.1580 | 1 |

## Per hour of play, medium activity

API spend only. Electricity for local processing is shown in its own column and is not part of any budget.

| Architecture | Speech-to-text | LLM chat | Vision | Memory + coaching | Web search | **AI operating cost / hour** | Electricity / hour (separate) |
|---|---|---|---|---|---|---|---|
| A. Full API | $0.55 | $0.89 | $0.02 | $0.16 | $0.01 | **$1.62** | $0.00 |
| B. Hybrid, Sonnet chat | $0.00 | $0.89 | $0.02 | $0.16 | $0.01 | **$1.07** | $0.02 |
| C. Hybrid economy | $0.00 | $0.05 | $0.02 | $0.00 | $0.01 | **$0.08** | $0.02 |
| H. Mixed (proposed default) | $0.00 | $0.25 | $0.02 | $0.08 | $0.01 | **$0.36** | $0.02 |
| D. Fully local | $0.00 | $0.00 | $0.00 | $0.00 | $0.01 | **$0.01** | $0.02 |
| E. Premium | $0.00 | $1.77 | $0.02 | $0.16 | $0.01 | **$1.96** | $0.02 |
| F. OpenAI hybrid | $0.16 | $0.39 | $0.04 | $0.03 | $0.01 | **$0.63** | $0.00 |
| G. Google hybrid | $0.00 | $0.18 | $0.07 | $0.03 | $0.01 | **$0.29** | $0.02 |

## Monthly AI operating cost (30 days), medium activity

API spend only, excluding electricity.

| Architecture | 1 h/day (30 h) | 2 h/day (60 h) | 4 h/day (120 h) | Electricity at 4 h/day (separate) |
|---|---|---|---|---|
| A. Full API | $48.69 | $97.39 | $194.78 | $0.00 |
| B. Hybrid, Sonnet chat | $32.13 | $64.27 | $128.54 | $2.40 |
| C. Hybrid economy | $2.45 | $4.91 | $9.81 | $2.40 |
| H. Mixed (proposed default) | $10.81 | $21.62 | $43.24 | $2.40 |
| D. Fully local | $0.30 | $0.60 | $1.20 | $2.40 |
| E. Premium | $58.68 | $117.37 | $234.74 | $2.40 |
| F. OpenAI hybrid | $18.94 | $37.87 | $75.75 | $0.00 |
| G. Google hybrid | $8.61 | $17.22 | $34.44 | $2.40 |

## Sensitivity to the activity slider (monthly AI operating cost, 2 h/day)

| Architecture | Low | Medium | High |
|---|---|---|---|
| A. Full API | $70.94 | $97.39 | $150.08 |
| B. Hybrid, Sonnet chat | $37.82 | $64.27 | $116.96 |
| C. Hybrid economy | $2.23 | $4.91 | $10.04 |
| H. Mixed (proposed default) | $14.19 | $21.62 | $36.26 |
| D. Fully local | $0.00 | $0.60 | $1.80 |
| E. Premium | $65.72 | $117.37 | $220.46 |
| F. OpenAI hybrid | $24.46 | $37.87 | $64.21 |
| G. Google hybrid | $8.94 | $17.22 | $32.94 |

## Worst case: high activity, 4 h/day (API spend only)

| Architecture | Monthly AI operating cost |
|---|---|
| A. Full API | $300.16 |
| B. Hybrid, Sonnet chat | $233.92 |
| C. Hybrid economy | $20.08 |
| H. Mixed (proposed default) | $72.53 |
| D. Fully local | $3.60 |
| E. Premium | $440.92 |
| F. OpenAI hybrid | $128.41 |
| G. Google hybrid | $65.87 |

**Electricity is reported separately.** The app's ledger, budgets and governor count API/provider spend only. Electricity for local processing (about $0.02 per hour, or $2.40 a month at 4 h/day) is an estimate shown in its own column and in the app's cost view under "not an API cost".

**Reading the tables.** Architectures A, B and E are what you would get by naively "using the good model for everything": $50–$240/month. C, D, G and H are all under $50/month even at 4 h/day medium activity. The difference between C ($0.10/h) and H ($0.38/h) is paying for Sonnet on the 20% of moments where a flat joke actually hurts, plus Sonnet rather than Haiku for the once-per-session memory and coaching passes, where writing quality is visible.

**Comparison with Not Real Live:** their $19.99/month plan buys 450 credits; their site does not say what one credit is, so it cannot be compared per hour. H at 2 h/day costs about the same and you see every cent.

---

## 5. Local vs. API vs. hybrid

| | Fully local (D) | Full API (A) | Hybrid (H, proposed) |
|---|---|---|---|
| Monthly cost (2 h/day) | ~$2 | ~$97 | ~$23 |
| Chat quality / personality distinctness | Weakest. 7–9B local models that fit beside a game sound samey and handle Spanglish poorly. | Best available. | Haiku for routine lines, Sonnet where it counts. Tunable. |
| GPU impact while gaming | High: LLM + vision + Whisper on the same GPU as GTA. Frame drops likely on 8–12 GB cards. | None beyond OBS. | Low: only Whisper small/turbo int8 (~1–2 GB VRAM) or CPU. |
| Latency | Variable under game load. | 1–3 s per call. | 1–3 s per call. |
| Privacy | Everything stays on the PC. | Transcript snippets, scene descriptions and small screenshots leave the PC. | Audio never leaves the PC. Text and 800px screenshots do. |
| Works offline | Yes. | No. | Degrades: chat goes quiet, transcript and memory keep recording. |
| Spanglish speech recognition | Whisper: fair; needs testing on your voice. | Deepgram multilingual: best code-switching, +$0.35–0.55/h. | Whisper by default; Deepgram as an optional backend if the Whisper test fails. |

Recommendation: **H**, with D's local pieces (STT, VAD, salience, memory storage, analytics math) and the option to flip any single role to another provider in config.

---

## 6. Cost controls: how each one is implemented

Every provider adapter returns real usage (input, cached input, output tokens, audio seconds). The engine multiplies it by a local price table and writes one row per call to a `spend_ledger` table in SQLite. Everything below reads that ledger. No estimate is trusted when a real usage number is available.

**6.1 Monthly spending limit**
- Setting: `budget.monthly_usd` (default $25). Resets on a day you choose.
- Engine checks the month-to-date sum before every paid call. At 80% the UI shows a yellow banner and the Director drops one activity tier automatically. At 100% all paid calls stop; the session keeps running in "silent" mode (transcript, memory recording, local analytics still work). Override requires typing the new limit, not clicking a button.
- Backstop outside the app: set a hard spend limit on the Anthropic Console workspace (and the equivalent on any other provider) at, say, 2× the app limit. If the app has a bug, the provider cuts it off.
- Use a dedicated workspace / API key for CHATTERBOX so its spend is visible separately in the provider dashboard.

**6.2 Per-session spending limit**
- Setting: `budget.session_usd` (default $2). Shown as a progress bar in the top bar next to the live total.
- Same 80% / 100% behaviour as monthly, scoped to the session. At 100% you get one dialog: "Session budget reached. Continue silent, extend by $1, or end session."

**6.3 Low-cost mode**
A single toggle that applies a preset: Haiku for 100% of beats, vision every 30 s with frame-diff, no web search, memory and coaching on Haiku, activity capped at "low". Model output: about $0.06/hour. It is also what the governor falls back to.

**6.4 Adaptive throttle ("cost governor")**
Runs every 60 s. Inputs: $/hour over the last 10 minutes, session and month budget remaining, time left at the current burn rate. Output: one of five tiers, each a config bundle:

| Tier | Chat model split | Vision interval | Activity cap | Triggered when |
|---|---|---|---|---|
| 4 Rich | 50% Sonnet | 8 s | high | user chose it and >50% budget remains |
| 3 Default | 20% Sonnet | 12 s | medium | normal |
| 2 Lean | 10% Sonnet | 20 s | medium | burn rate would exhaust session budget before the session's typical length |
| 1 Low-cost | 0% Sonnet | 30 s | low | <20% of session or month budget remains |
| 0 Silent | no paid calls | off | off | budget reached, provider error streak, or offline |

The governor only moves one tier per minute, down fast and up slow, so chat does not flicker. The current tier and the reason are always visible in the Director panel.

**6.5 Local processing wherever practical**
Already local in the design: voice-activity detection (silero-vad), speech-to-text (faster-whisper), game-audio loudness and spike detection, perceptual frame diffing (decides whether to spend a vision call at all), salience scoring and pacing (the Director's rules), anti-repetition checks, memory storage and full-text retrieval, all session analytics math (talk ratio, silences, repetition counts, question-response matching), the spend ledger and governor. Optional later: local embeddings on CPU for better memory retrieval, local LLM via Ollama as a selectable provider for people with spare GPU headroom.

**6.6 Other cost hygiene baked in**
- One shared cached system prefix per session instead of one per persona (cache reads are 10–20× cheaper than fresh input).
- `effort: low` on chat and vision calls. Thinking tokens are billed as output.
- Fresh-input budget per call enforced by the prompt builder (truncate transcript and chat windows to token limits, retrieve at most N memories).
- Vision skips unchanged frames and pauses entirely when the scene is a menu or loading screen for more than a minute.
- The Director's "stay quiet" decision costs nothing. Most events never reach a model.
- Live $/hour and session total always on screen. A monthly email-style summary in the app: hours, cost, cost per hour, which model took what share.

---

## 7. Provider abstraction: changing models without rebuilding

The engine never talks to a vendor SDK directly. It talks to four small interfaces, and a config file maps **roles** to **providers and models**.

```
engine/
  providers/
    base.py          # LLMProvider, VisionProvider, STTProvider, EmbeddingProvider (abstract)
    anthropic_llm.py # Anthropic SDK adapter (chat + vision)
    openai_llm.py    # OpenAI-compatible adapter (also covers Groq, OpenRouter, LM Studio, Ollama)
    gemini_llm.py
    whisper_local.py # faster-whisper
    deepgram_stt.py
    openai_stt.py
    mock.py          # deterministic fake for tests and offline UI work
    registry.py      # name -> class, builds from config, no vendor imports elsewhere
  pricing.yaml       # per-model prices; editable without a code change
  config.yaml        # role routing (below)
```

```yaml
# config.yaml (excerpt)
roles:
  chat.default:   {provider: anthropic, model: claude-haiku-5-5,  effort: low}
  chat.keymoment: {provider: anthropic, model: claude-sonnet-5-5, effort: low}
  vision:         {provider: anthropic, model: claude-haiku-5-5,  effort: low}
  memory:         {provider: anthropic, model: claude-sonnet-5-5}
  coaching:       {provider: anthropic, model: claude-sonnet-5-5}
  stt:            {provider: whisper_local, model: large-v3-turbo-int8, device: cuda}
routing:
  keymoment_share: 0.20      # fraction of beats that use chat.keymoment
  keymoment_triggers: [salience>0.7, direct_question, persona_exchange]
budget:
  monthly_usd: 25
  session_usd: 2
  governor: auto
```

Rules that make the swap real:

1. **One request/response shape.** The engine builds a `ChatRequest` (system prefix, messages, max tokens, effort hint, wants-JSON flag) and gets back a `ChatResponse` (text, parsed JSON if asked, usage, latency, provider error class). Adapters translate to and from vendor formats, including prompt caching, image encoding and structured output, each in the vendor's own way.
2. **Capabilities are declared, not assumed.** Each adapter reports `supports_vision`, `supports_cache`, `supports_json_schema`, `max_image_px`. The registry refuses a config that routes `vision` to a text-only model and says why.
3. **Prices live in data.** `pricing.yaml` is keyed by provider and model; the ledger joins usage to it. A new model is a new YAML entry.
4. **Prompts are model-agnostic by default, with optional per-provider overrides.** Persona voice bibles are plain data. If one vendor needs a different nudge to stay in character, that goes in a small override file, not in the persona.
5. **Fallbacks are config.** Each role may list a fallback chain (`claude-sonnet-5-5 → claude-haiku-5-5 → silent`). A refusal, rate limit or outage moves down the chain and the governor logs it.
6. **The mock provider is first-class.** The whole UI, Director, memory and analytics run against it with no key and no cost, which is how we will build and test Phase 1 before spending a cent.
7. **Keys are per provider, stored in Windows Credential Manager** under `chatterbox/<provider>`; the config file holds no secrets.

Swapping Anthropic for OpenAI, Gemini, Groq or a local Ollama model is therefore an edit to `config.yaml` and, for a brand-new vendor, one adapter file of roughly 150 lines.

---

## 8. Recommendation

1. Adopt **H** as the default configuration: Haiku 5.5 for routine chat, Sonnet 5.5 for ~20% key-moment beats, Haiku 5.5 vision with frame-diffing, Sonnet 5.5 for the once-per-session memory and coaching passes, local Whisper for speech, local everything else.
2. Set defaults of **$25/month and $2/session**, governor on auto. You can raise them any time; the point is that the floor is safe.
3. Build Phase 1 entirely on the **mock provider**, then do a **one-week measured trial** with real keys and a $10 cap. The ledger will tell us the real tokens per call, the real cache hit rate and the real Whisper accuracy on your voice. Then we retune the assumptions in `cost_model.py` with measured numbers instead of estimates.
4. Keep Deepgram and the other vendors as **adapters we can turn on**, not as dependencies we start with.

What this does not cover: your own electricity beyond a rough $0.02/h, and any future subscription if CHATTERBOX becomes a product with hosted pieces. Both are outside the per-call API costs this analysis is about.

---

## 9. Sources

- Anthropic pricing: https://platform.claude.com/docs/en/about-claude/pricing (trackers: https://bearly.ai/guides/claude-api-pricing, https://khadim.tech/blog/claude-api-pricing, https://benchlm.ai/anthropic/api-pricing)
- OpenAI pricing: https://openai.com/api/pricing (trackers: https://benchlm.ai/openai/api-pricing, https://www.cloudzero.com/blog/openai-pricing/); gpt-4o-mini-transcribe model page: https://developers.openai.com/api/docs/models/gpt-4o-mini-transcribe; whisper pricing: https://www.activepieces.com/blog/openai-whisper-api-pricing-per-minute-rates-2026.md
- Google Gemini pricing: https://ai.google.dev/gemini-api/docs/pricing (trackers: https://benchlm.ai/google/api-pricing, https://aibusinessweekly.net/p/gemini-api-pricing)
- Groq pricing: https://www.groq.com/pricing
- Deepgram pricing: https://deepgram.com/pricing (trackers: https://www.usagepricing.com/blueprint/activity/deepgram-2026-11-16-streaming-stt-promo-returns)
- Haiku 5.5 image tokenization: https://mixed-news.com/en/claude-haiku-5-5-high-resolution-image-tier-visual-tokens-2-5-times/
- faster-whisper VRAM: https://github.com/SYSTRAN/faster-whisper
