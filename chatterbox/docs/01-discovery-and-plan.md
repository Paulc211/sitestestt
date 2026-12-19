# CHATTERBOX — Discovery & Planning Report

**Status:** Draft for approval. No application code has been written yet.
**Date:** 2026-12-18
**Author:** Claude (lead engineer), for Paul

---

## 0. What this document is

The brief asked for discovery before building: inspect the PC, research competitors,
recommend an architecture, surface the hard problems, separate local vs. API work,
estimate operating cost, and lay out a phased roadmap with the smallest useful first
version. This document covers all of that. Items that could not be completed from a
cloud session are marked **BLOCKED** with what is needed to unblock them.

---

## 1. Environment inspection — BLOCKED (PC was off)

This session runs in a Linux cloud container, not on the gaming PC. The PC was shut
down, so hardware, Python, Node, OBS and microphone details could not be read.

**Unblock options (either works):**

1. Run `chatterbox/tools/inspect_pc.ps1` in PowerShell on the PC and paste the output
   (or commit the generated `pc-report.txt`). It is read-only: it collects CPU, GPU/VRAM,
   RAM, Windows build, Python/Node/Git versions, OBS install and obs-websocket config,
   and audio devices. It changes nothing.
2. Connect the PC through Remote Control in the Claude desktop app so a future session
   can run commands there directly.

**What the hardware decides:**

| Question | Why it matters |
|---|---|
| GPU model and VRAM | Whether local speech-to-text (faster-whisper) can share the GPU with GTA without stutter, or should run on CPU / API. |
| CPU cores | CPU-only speech-to-text and audio analysis headroom while gaming + OBS encode. |
| RAM | Running the engine + Chromium-based UI + OBS + game simultaneously. |
| OBS version | obs-websocket v5 ships with OBS 28+. Older needs a plugin. |
| Mic setup | Whether to capture from the device directly or via an OBS audio source. |

Until the report is in, the architecture below assumes a mid-to-high-end gaming PC
(8+ core CPU, 16–32 GB RAM, NVIDIA GPU with 8+ GB VRAM) and avoids anything that would
only work on top-end hardware.

---

## 2. Competitor research

Summary first: **simulated-audience tools already exist, including two close ones.**
None of them does the four things the brief cares most about at the same time:
genuinely distinct personalities, structured long-term memory, natural English/Spanish
code-switching, and creator coaching.

### 2.1 The closest competitors

| Product | Type | What it does well | Where it is weak (opportunity) |
|---|---|---|---|
| **Not Real Live** (notreallive.com) | Commercial Windows desktop app. $9.99 / $19.99 / $39.99 per month for 200 / 450 / 900 credits. | Closest to the CHATTERBOX vision: OBS WebSocket, vision analysis, audio transcription, real-time generated chat. Already monetized. | Credit metering makes cost opaque to users. No visible personality system, memory, or coaching. No sign of Spanish / code-switching. Site could not be fetched from this session, so no first-hand feature audit yet. |
| **Hype Ghost** (open source, Electron) | Local-only practice tool. | Clean design: OBS screenshots over WebSocket, up to 4 "ghost" viewers that react to each other, energy dial, session summary memory, cross-stream memory, per-game "screen guide," clip "Moments" with OBS replay buffer. Uses Claude by default. Reported cost ≈ $0.20/hour on Sonnet. | Max 4 personas, no structured memory (rolling summary only), relies on the LocalVocal OBS plugin for mic (known to crash OBS), API key stored unencrypted, English-only cast by default, no coaching. Essentially one developer, 0 stars. |
| **StreamSim** (open source, Node) | Local tool with RTMP ingest from OBS. | Big feature surface: 220+ personas, game packs, 4 languages incl. Spanish, OBS scene collection, 5-minute event memory, "channel lore" over time. Works without any AI using motion/volume/OCR heuristics. | Breadth over depth: personas are templates, not voices; 5-minute memory; Spanish is a translation setting, not code-switching; heavy (RTMP + ffmpeg); AI brain optional so default output is heuristic chatter. |
| **CrowdChat** (open source, Next.js + Redis) | Mic-reactive simulated chat. | Smart cost architecture: Tier 0 local "hype detector" + message bank, Tier 1 batch LLM refill every 3–5 min, Tier 2 rare reactive calls. Anti-repetition via trigram similarity. | Mostly template slot-filling, so it sounds canned. Heavy setup (Redis). Thin personas. No vision. No coaching. |
| **PractiStreamer** (commercial web) | Web practice tool with "personalized feedback." | Positioned on coaching, which validates that market. | Web-only, not a desktop/OBS-native experience. Site could not be fetched from this session. |
| **AI Streamer Companion**, Perchance / websim simulators, fake-chat generators | Toys and content tools. | Prove demand for the concept. | Static or scripted chat; not live-aware. Not real competitors. |

### 2.2 What this means for CHATTERBOX

Everyone has "AI bots that react to the screen." The gaps are:

1. **Character depth.** Nobody ships personas with a real voice bible, consistent
   vocabulary, opinions, and relationships to each other. Everyone's bots sound like the
   same model in different hats.
2. **Memory that is structured, not a rolling summary.** Episodic events, facts the
   streamer has told chat, running jokes, per-persona relationships, recalled selectively.
3. **Real Spanglish.** Mexican slang and code-switching mid-sentence, not translated
   English.
4. **Coaching.** Post-session feedback on talk ratio, dead air, question response rate,
   clip moments. Only PractiStreamer gestures at this.
5. **A director that knows when to shut up.** Competitors either spam or use crude energy
   sliders. Timing is where "feels like real people" lives.
6. **Transparent cost.** Show the user real dollars per hour, not credits.

Also worth knowing: every serious competitor labels output as simulated and warns
against passing it off as real viewers on a public stream (Twitch treats fake engagement
as a violation). CHATTERBOX should carry the same "simulated audience" label on the
overlay by default. This is a practice tool and a co-host, not a viewbot.

---

## 3. Recommended architecture

### 3.1 Shape

A **local Python engine** that owns all intelligence and state, a **web-based UI**
(React) that the engine serves, and a **thin desktop shell** around that UI. The OBS
overlay is the same web stack loaded as an OBS Browser Source.

```
┌──────────────────────────────────────────────────────────────────┐
│  Desktop shell (Tauri 2, later) ── wraps http://127.0.0.1:PORT   │
│  ┌────────────────────────────────────────────────────────────┐  │
│  │  React UI: Chat · Control Panel · Cast · Memory · Review    │  │
│  └────────────────────────────────────────────────────────────┘  │
└──────────────────────────────▲───────────────────────────────────┘
                               │ WebSocket (events) + REST (settings)
┌──────────────────────────────┴───────────────────────────────────┐
│  CHATTERBOX Engine (Python 3.12, asyncio)                         │
│                                                                   │
│  Inputs                      Core                      Outputs    │
│  ┌─────────────┐   events   ┌──────────────┐  msgs   ┌─────────┐ │
│  │ Mic → VAD → │──────────▶ │   Director   │───────▶ │ Chat    │ │
│  │ STT         │            │  (pacing,    │         │ stream  │ │
│  ├─────────────┤            │   who talks, │         ├─────────┤ │
│  │ OBS shots → │──────────▶ │   silence)   │         │ Overlay │ │
│  │ Scene state │            └──────┬───────┘         ├─────────┤ │
│  ├─────────────┤                   │                 │ Clip    │ │
│  │ Game audio  │──────────▶ ┌──────▼───────┐         │ markers │ │
│  │ (loudness)  │            │ Persona      │         └─────────┘ │
│  └─────────────┘            │ agents (N)   │                      │
│                             └──────┬───────┘                      │
│                             ┌──────▼───────┐  ┌────────────────┐  │
│                             │ Memory store │  │ Session        │  │
│                             │ SQLite+FTS5  │  │ analytics      │  │
│                             └──────────────┘  └────────────────┘  │
└───────────────────────────────────────────────────────────────────┘
                 │ HTTPS                      │ obs-websocket v5
          Claude API (LLM + vision)      OBS Studio (screenshots,
                                          scene, replay buffer)
```

### 3.2 Why these choices

| Decision | Choice | Reasoning |
|---|---|---|
| Engine language | **Python 3.12** | Best ecosystem for audio (sounddevice, silero-vad, faster-whisper), OBS (obsws-python), SQLite, and the Anthropic SDK. You named it as a preference. |
| UI technology | **React + Vite + Tailwind** | The OBS overlay must be HTML anyway (Browser Source). Using one web stack for both the app and the overlay halves the UI work. Looks modern without fighting Qt styling. |
| Desktop shell | **Phase 1: pywebview** (a native window around the local URL, pip-installable). **Later: Tauri 2** for a small signed installer with the Python engine as a sidecar. | Avoids a Rust toolchain while we are proving the engine. Tauri gives a ~10–20 MB shell vs ~200 MB for Electron when it is time to distribute. |
| Audience LLM | **Claude** (see §6 for model tiers) via the official Anthropic Python SDK, behind a `Provider` interface so models can be swapped. | Strong character writing and Spanish. Prompt caching keeps persona prompts cheap. Interface keeps the door open for other providers later. |
| Vision | OBS `GetSourceScreenshot` every N seconds at ~800px wide → Claude vision call that returns a **compact structured scene state** (location, activity, HUD state, notable event). Personas never see the image; they read the state. | Decouples cost from the number of personas. One cheap vision call feeds the whole cast. |
| Speech-to-text | **faster-whisper** locally (small or large-v3-turbo, int8) with silero-vad, **or** Deepgram Nova-3 multilingual streaming as an optional API backend. Decide after hardware report. | Whisper is free and private but uses 1–3 GB VRAM and handles Spanglish unevenly. Nova-3 multilingual is built for code-switching, ~300 ms latency, ≈ $0.35–0.55 per hour. |
| Memory | **SQLite** with FTS5 full-text search; schema for episodic events, streamer facts, running jokes, persona relationships, session summaries. Embeddings (local, CPU, `fastembed`) added only if keyword retrieval proves insufficient. | Zero-infra, single file, easy to back up and inspect. Structured tables mean prompts get *relevant* memories, not the whole history. |
| Secrets | Windows Credential Manager via `keyring`. Never in config files or logs. | Hype Ghost stores the key in plaintext; we should not. |
| OBS integration | `obsws-python` (obs-websocket v5): screenshots, current scene, replay-buffer save for clip markers, optional text/visibility toggles. | Built into OBS 28+. No plugin to install. |
| Packaging | PyInstaller for the engine; Tauri bundle for the shell (later). | Standard, well-trodden. |

### 3.3 The Director (the part that makes it feel real)

The Director is a rule-plus-model loop, not just "call the LLM on every event."

1. **Event bus** receives: transcript segments, scene-state changes, loudness spikes,
   silence timers, user actions (pause, mute, mark clip).
2. **Salience scoring** (local, instant): how interesting is this? A crash in GTA scores
   high; routine driving scores near zero; the streamer asking chat a direct question
   scores high.
3. **Who reacts** is chosen per persona from: salience × persona interest × persona
   activity level × time since they last spoke × randomness. Most events produce zero
   messages. The Lurker's threshold is very high; the Troll's is low for failures.
4. **Beat planning**: when someone reacts, the Director may plan a short exchange
   (A says, B replies, C piles on) with realistic gaps (1.5–8 s), typing-length-based
   delays, and a cap on messages per minute from the activity slider.
5. **Anti-repetition**: recent-message similarity check + persona phrase cooldowns.
6. **Silence policy**: after N seconds of quiet, a persona *may* nudge, with a cooldown,
   so chat never nags.

This is the same insight CrowdChat had (most of the time, no API call), applied with
real LLM generation when it fires rather than template fill.

### 3.4 Personas

Each persona is a data file (YAML/JSON) with: name, handle, avatar color, one-paragraph
identity, voice rules (vocabulary, sentence length, punctuation habits, emoji budget,
language mix %), interests and triggers, relationships to other personas, activity level,
and 8–12 example messages in their voice. The engine builds a cached system prompt from
it. Users can create and edit personas in the UI.

---

## 4. Biggest technical challenges (ranked)

1. **Distinct voices from one model.** Risk: everyone sounds like Claude. Mitigation:
   voice bibles with examples, per-persona constraints enforced in post (length,
   emoji budget), a lightweight offline "does this sound like the Troll?" judge used
   during tuning, and persona-level phrase blacklists. This needs iteration with you
   listening, not just engineering.
2. **Timing and restraint.** Real chat is bursty and mostly silent. The Director's
   scoring and pacing need tuning sessions with real gameplay.
3. **Spanglish speech recognition.** Whisper tends to pick one language per segment.
   Needs a test on *your* voice with both backends before committing. Deepgram Nova-3
   multilingual is the safer bet for code-switching if local Whisper fails the test.
4. **Gameplay understanding on a budget.** A screenshot every 10–20 s misses fast
   events. Mitigation: pair periodic vision with cheap continuous signals (game audio
   loudness spikes, your own reaction in the mic, scene-state diffs) so a crash triggers
   an immediate capture rather than waiting for the next tick. A GTA "screen guide"
   (what the HUD means) improves accuracy, as Hype Ghost found.
5. **Memory relevance.** Dumping history makes bots tedious and expensive. Needs the
   structured schema plus post-session consolidation (an LLM pass that turns the
   session log into facts, jokes, and moments).
6. **Never hallucinating real-world references.** Default behaviour when a reference is
   unclear: ask ("which stream bro?"). Web retrieval (Claude's server-side web search
   tool) only when the reference is specific and the user has enabled it; results cited
   internally and personas told to speak only from retrieved facts.
7. **GPU contention.** Only STT runs locally on the GPU, small and int8, or on CPU /
   API if the hardware report says VRAM is tight. No local LLM or vision model while gaming.
8. **Latency.** Target: reaction to an event visible in chat within 2–6 s (real chat has
   similar delay). Vision call ~1–2 s, persona call ~1–2 s with Haiku/Sonnet at low effort,
   plus deliberate "human" delay.
9. **Resilience.** API outages, OBS disconnects, mic device changes: the engine degrades
   (e.g., personas go quiet, UI shows status) instead of crashing or blocking OBS.

---

## 5. Local vs. API

| Capability | Runs locally | Uses API | Notes |
|---|---|---|---|
| Voice activity detection | ✅ silero-vad (CPU) | | Tiny, instant. |
| Speech-to-text | ✅ faster-whisper (GPU int8 or CPU) | optional Deepgram Nova-3 | Decide after hardware + Spanglish test. |
| Game audio loudness / spikes | ✅ numpy | | Cheap salience signal. |
| OBS screenshots | ✅ obs-websocket | | Local network only. |
| Scene understanding | | ✅ Claude vision | Local VLMs would compete with the game for GPU. |
| Persona message generation | | ✅ Claude | Core quality driver. |
| Director scoring / pacing | ✅ rules | | No API cost. |
| Memory storage and retrieval | ✅ SQLite + FTS5 | | Embeddings optional, CPU. |
| Memory consolidation (post-session) | | ✅ Claude | One call per session. |
| Creator coaching analysis | ✅ metrics (talk ratio, silences) | ✅ Claude for narrative feedback | Mostly local math. |
| Public-info retrieval | | ✅ Claude web search tool (opt-in) | Off by default. |
| Secrets | ✅ Windows Credential Manager | | |

---

## 6. Operating cost estimate

> **Superseded by `02-cost-analysis.md` (2026-12-19).** That document models 1/2/4-hour days, seven architectures, and recommends a mixed Haiku/Sonnet routing at about $0.38 per hour instead of Sonnet-for-everything. The figures below are kept for history.

Prices are the current Anthropic list prices (per million tokens): Haiku 5.5 $0.10 in /
$0.50 out; Sonnet 5.5 $2 / $10; Opus 5.5 $4 / $20. Deepgram Nova-3 multilingual
streaming is roughly $0.35/hour on its current promotional rate (regular rate ≈ $0.55/hour).

**Assumptions for one hour of active play at medium activity:** ~150 persona
generations (each ~3k fresh input tokens + cached persona prompt, ~150 output tokens),
~180 vision calls (one 800px screenshot ≈ 1.2k tokens + ~120 output tokens), one
consolidation call at session end.

| Configuration | LLM cost / hour | With Deepgram STT | Notes |
|---|---|---|---|
| **Economy:** Haiku 5.5 for everything | ≈ $0.08–0.12 | ≈ $0.45 | Cheapest. Personalities will be flatter; good for testing pacing. |
| **Recommended start:** Sonnet 5.5 for personas, Haiku 5.5 for vision, Opus 5.5 for post-session consolidation + coaching | ≈ $1.00–1.50 | ≈ $1.40–2.00 | Where I would begin. Noticeably better character writing. |
| **Premium:** Opus 5.5 for personas | ≈ $2.50–3.50 | ≈ $3.00–4.00 | Only if Sonnet voices are not distinct enough after tuning. |

At 20 hours of play per month the recommended tier is roughly **$20–40/month**, or
**$2–3/month** on economy. Local Whisper removes the STT line entirely. For reference,
Not Real Live charges $9.99–$39.99/month for metered credits, so a direct-API model has
room to be both cheaper for you and transparent (the UI should show live $/hour).

Tuning levers already identified: prompt caching on persona prompts (cache reads are
~10× cheaper than fresh input), `effort: low` on persona calls, fewer vision ticks when
the scene is static, and the Director suppressing most events before any call is made.

---

## 7. Phased roadmap

| Phase | Goal | Key deliverables | Exit test |
|---|---|---|---|
| **0. Discovery** (this doc) | Decide stack, scope, MVP. | This report, UI mockup, PC inspection script. | You approve. |
| **1. "Talk to chat" MVP** | A cast that hears you and talks back, in-app and in OBS. | Engine skeleton; mic → VAD → STT; Director v1 (salience, pacing, silence policy); 4 starter personas (Troll, Homie, Mexican Homie, GTA Nerd) with voice bibles; in-session memory; React chat view + OBS Browser Source overlay with "simulated audience" label; pause / mute / reset; activity slider; live $/hour meter; secrets in Credential Manager. | 30-minute GTA session where chat feels responsive, varied, and quiet when it should be. Transcript of what each persona said reviewed by you. |
| **2. Eyes on the game** | Chat reacts to gameplay, not only speech. | OBS screenshot loop; scene-state extraction; event detection (crash, death, wanted level, mission start) via vision + audio spikes; GTA screen guide; Director uses scene events. | Crash into a wall → relevant roast within ~5 s without you saying anything. |
| **3. Memory & regulars** | Chat remembers across sessions. | Structured memory schema; retrieval into persona prompts; post-session consolidation; "The Regular" and "The Lurker" personas; Memory browser in UI (view/edit/forget). | Next-day session references yesterday's embarrassing moment unprompted, once, naturally. |
| **4. Desktop polish** | Feels like a product. | Tauri 2 shell + installer; Cast editor; Settings (language mix, OBS, mic, models, budget cap); session history; clip markers via OBS replay buffer + hotkey. | Fresh Windows install → running in under 10 minutes. |
| **5. Creator coaching** | Post-session review. | Talk ratio, dead-air map, repetition detection, question-response rate, reaction heat map, clip suggestions, constructive narrative summary. | You find the review useful and non-discouraging across 3 sessions. |
| **6. Expansion** | Beyond GTA and beyond gaming. | Game packs; Just-Chatting / TikTok / podcast modes; opt-in public-info retrieval; Spanish-first cast presets; billing/licensing if productized. | TBD with you. |

Each phase ends with a tested, runnable build before the next starts.

---

## 8. Smallest genuinely useful first version

**Phase 1 above.** No vision, no cross-session memory, no desktop installer. Just:
you talk while playing, four distinct personas respond in your chat window and OBS
overlay with believable timing, and you can pause, mute, reset, and see what it costs.

That alone delivers the core promise: practicing talking to an audience that talks back.
Vision (Phase 2) is the next most valuable addition and is architected in from day one
(the event bus and scene-state slot exist in Phase 1 with no producer).

---

## 9. Decisions needed from you

1. **Stack approval:** Python engine + React UI + pywebview now / Tauri later. OK?
2. **LLM tier to start:** recommended Sonnet 5.5 personas + Haiku 5.5 vision. OK, or
   start on economy?
3. **Speech-to-text:** test both local Whisper and Deepgram on your voice in Phase 1,
   then choose? (Deepgram needs an account; Whisper needs the hardware report.)
4. **Repository:** CHATTERBOX should live in its own repo (`chatterbox`), not inside
   this static-sites repo. Shall I create one, or keep working under `chatterbox/` here?
5. **Monthly budget ceiling** for API spend during development, so the engine can
   enforce a hard cap.
6. **PC report:** run `chatterbox/tools/inspect_pc.ps1` when the PC is on, or connect
   it via Remote Control.

---

## 10. Sources

- Not Real Live — https://notreallive.com/ (pricing from site snippets; page not fetchable from this session)
- Hype Ghost — https://github.com/MyNamesEMurray/hype-ghost
- StreamSim — https://github.com/DarkMonkey98/StreamSim
- CrowdChat — https://github.com/Omkar035-tech/ai-chatbots
- PractiStreamer — https://www.practistreamer.com/ (not fetchable from this session)
- obsws-python — https://github.com/onyx-and-iris/obsws-python
- faster-whisper — https://github.com/SYSTRAN/faster-whisper
- Deepgram pricing — https://deepgram.com/pricing
- Anthropic pricing — https://platform.claude.com/docs/en/about-claude/pricing
- Tauri vs Electron (2026 comparisons) — https://dev.to/hiyoyok/tauri-v2-vs-electron-after-6-months-of-real-development-my-honest-take-2ic0
