# CHATTERBOX — Phase 1 Implementation Plan (mock-only build)

**Date:** 2026-12-19 · **Status:** for approval before coding.
**Rule for Phase 1:** no API keys, no paid calls, no paid accounts, no expensive AI features. Every AI role runs on a mock or local provider. The architecture is the real one; only the providers are stand-ins.

---

## Part A — Clarifications you asked for

### A1. How the $75/month worst case is calculated

The worst case is **activity slider on high, 4 hours a day, 30 days = 120 hours**, on the proposed mixed architecture. Everything is from `tools/cost_model.py`.

| Component | Medium activity (per hour) | High activity (per hour) | What changes |
|---|---|---|---|
| Persona beats | 120 calls: 96 Haiku + 24 Sonnet = **$0.253** | 240 calls: 192 Haiku + 48 Sonnet = **$0.459** | Calls double. Haiku part: $0.040 → $0.078. Sonnet part: $0.213 → $0.381. |
| Vision | 150 frames on Haiku = **$0.018** | 300 frames on Haiku = **$0.036** | Capture interval drops from 12 s to 8 s; after frame-diff skipping, calls double. |
| Memory + coaching | **$0.079** | **$0.079** | Unchanged: one pass per session, scales with session length, not with chat activity. |
| Other | 1 web search + electricity = **$0.030** | 3 web searches + electricity = **$0.050** | Web search is opt-in; $0.01 each. |
| **Total per hour** | **$0.380** | **$0.624** | |
| **× 120 hours** | **$45.64** | **$74.93** | |

One Sonnet beat costs $0.0070: cache read of the 9,000-token persona prefix ($0.0009) + 1,800 fresh input tokens ($0.0036) + 250 output tokens ($0.0025). One Haiku beat costs $0.0004. So at high activity the 48 Sonnet beats per hour are 61% of the whole hourly bill. That is why the governor's first move when money gets tight is to cut the Sonnet share, not the message count.

Also worth knowing: $75 is a ceiling the budget never lets you reach. With the default $25/month cap, the governor starts leaning out at $20 and stops paid calls at $25.

### A2. Model names and prices: verification status

Verified today against the **official Anthropic pricing page** (`platform.claude.com/docs/en/about-claude/pricing`, fetched 2026-12-19) and the Anthropic-maintained model reference bundled in this session:

| Model ID | Input | Cache write (5 min / 1 h) | Cache read | Output | Status |
|---|---|---|---|---|---|
| `claude-haiku-5-5` (prompts ≤100K) | $0.10 | $0.125 / $0.20 | $0.01 | $0.50 | **Verified, matches model** |
| `claude-sonnet-5-5` | $2.00 | $2.50 / $4.00 | $0.10 | $10.00 | **Verified, matches model** |
| `claude-opus-5-5` | $4.00 | $5.00 / $8.00 | $0.20 | $20.00 | **Verified, matches model** |
| Web search tool | $10 per 1,000 searches plus tokens | | | | **Verified** |

Two details from the official page that affect us: Haiku 5.5 prompt length counts cache reads too, so our ~11K-token prompts stay far under the 100K threshold; and US-only inference (`inference_geo`) adds a 1.1× multiplier, so we leave it on global routing.

Also verified today against the **official OpenAI** (`developers.openai.com/api/docs/pricing`), **Google** (`aistudio.google.com/docs/pricing`) and **Deepgram** (`deepgram.com/pricing`) pages, all matching doc 02 and `cost_model.py`:

| Model / service | Official price | Status |
|---|---|---|
| `gpt-5.4-mini` | $0.75 in / $4.50 out / $0.075 cached | Verified |
| `gpt-5.4-nano` | $0.20 in / $1.25 out / $0.02 cached | Verified |
| `gpt-transcribe` | $0.0045 per audio minute | Verified |
| `whisper-1` | $0.006 per audio minute | Verified |
| `gemini-3.5-flash-lite` | $0.30 in / $2.50 out / $0.03 cached (+$1 per MTok-hour cache storage) | Verified |
| `gemini-3.8-flash` | $0.75 / $3.75 through 2026-12-31, then $1.50 / $7.50 | Verified |
| Deepgram Nova-3 multilingual streaming | $0.0058/min promo (was $0.0092), Growth $0.0050 | Verified |
| Groq Llama 3.3 70B | $0.59 / $0.79 | **Unverified** (host not reachable); not used in any proposed configuration |

The app enforces verification status in code: `pricing.yaml` carries `verified_on` and `source` per model, and the registry refuses to route a role to a model whose price entry is unverified unless you set `allow_unverified_pricing: true`. When a real key is first added (Phase 2), the app calls the provider's free model-list endpoint once to confirm the model ID exists before it is selectable.

### A3. The monthly limit is enforced, not displayed

Enforcement lives in **one choke point**. No code path reaches a provider adapter except through `ProviderGateway`, and `ProviderGateway` cannot make a call without a budget reservation.

```
Director / Memory / Coaching
        │  request(role, payload)
        ▼
ProviderGateway
   1. estimate = pricing.estimate(role.model, payload)        # tokens counted locally
   2. token = BudgetGate.reserve(estimate, scope=[session, month])
        ├─ raises BudgetExceeded  →  caller gets a typed error, no call made
        └─ ok: reservation row written to spend_ledger (status=reserved)
   3. response = adapter.call(payload)                        # the only place vendor SDKs run
   4. BudgetGate.settle(token, response.usage)                # row updated with real usage + cost
   5. Governor.observe()                                      # may change tier for next call
```

- Limits are config (`budget.monthly_usd`, `budget.session_usd`) and are read fresh on every reservation, so changing them takes effect immediately.
- The ledger is SQLite with a unique reservation id; a crash between reserve and settle leaves a `reserved` row that is settled at its estimate on next start, so a crash can never under-count.
- Month-to-date is computed from the ledger, never from an in-memory counter.
- Soft threshold (80%) only informs the governor and UI. Hard threshold (100%) makes `reserve()` raise. There is no "continue anyway" button; raising the limit is a typed settings change that is itself logged.
- Mock providers go through the same gateway and report **simulated usage**, so the budget, ledger and governor are fully exercised and tested in Phase 1 with zero real spend. A test suite proves: reservation refused at the cap, settle corrects estimates, crash recovery, limit change takes effect without restart, and no adapter is importable from outside the gateway module (an import-boundary test).
- Outside the app, you set a hard spend limit on the provider console as a second wall. The app reminds you to do this when a key is added.

### A4. Budget exhausted = keep running, never crash

Every role has a **terminal fallback that costs nothing**: `chat → local BanterEngine`, `vision → local frame-diff heuristics only`, `stt → local Whisper (Phase 2) or typed input`, `memory → store raw, consolidate later`, `coaching → metrics only, no written notes`. When `BudgetExceeded`, a provider error streak, or offline status occurs, the governor moves to tier 0 (Silent) and the role resolver returns the local fallback. Callers never see an exception from the gateway; they get a response tagged with `source: local` and the UI shows a banner ("Budget reached, running on local audience"). The session keeps recording transcript, events and memory, so the review still works. This path is tested by running a full simulated session with `budget.session_usd: 0`.

### A5. Providers and models change through configuration

`config.yaml` maps roles to `{provider, model, options}`. `providers/registry.py` builds adapters from that map, validates capabilities (a text-only model cannot take the vision role), and checks pricing verification. The config is hot-reloaded: saving the file or changing a setting in the UI rebuilds the routing table for the next call, no restart. Phase 1 ships with `provider: mock` for every role and `provider: local` for the banter engine; Phase 2 adds `anthropic` and `whisper_local` adapters without touching the engine, Director, UI or memory code. An adapter is one file implementing one interface; the test suite runs the same contract tests against every adapter, mock included.

### A6. Entertaining when expensive models are unavailable

Three layers keep chat alive at any budget:

1. **BanterEngine (local, free, always available).** Per-persona *line banks* (several hundred lines each, written in the persona's voice and tagged by trigger: crash, death, win, silence, question, menu, Spanish-mix, roast, hype), slot-filling with live context (car name, wall-crash count, game location, what you just said), scheduled *callbacks* ("he said that last stream too" twenty seconds to five minutes later), *bits* (short scripted two-to-three-persona exchanges the Director can start when nothing is happening), and memory-driven *running jokes* pulled from the session and past sessions. Anti-repetition via recent-line similarity and per-line cooldowns. This is the entire chat in Phase 1, and the floor in every later phase.
2. **Line harvesting.** When Sonnet or Haiku generate a good line in a real session, it is saved to that persona's bank with its trigger tags. The banks get better, and more personal, the longer you use it, which makes the free tier improve over time rather than stay generic.
3. **Haiku as the middle tier.** Cheap enough to run at any activity level; the governor keeps it long after Sonnet is cut.

The Director's pacing and restraint rules are identical across layers, so timing, silence handling and persona activity levels feel the same whether the words came from Sonnet, Haiku or the bank. Quality drops a notch; the *audience* does not disappear.

---

## Part B — Phase 1 scope

| Area | Phase 1 (real code, simulated data) | Deferred to Phase 2+ |
|---|---|---|
| Desktop app | Windows window (pywebview) around the local web UI; tray icon; single-instance | Tauri shell + installer |
| Chat interface | Live chat, persona colours, streamer transcript lines, event chips, Director notes | |
| Personalities | 6 personas as data files with voice bibles and line banks; Cast screen to view, edit, enable/disable, set activity level; create new persona | LLM-generated lines |
| Director | Event bus, salience scoring, who-speaks selection, beat planning, pacing, silence policy, anti-repetition, activity/language/roast controls, tier governor | |
| Providers | Interfaces, registry, config routing, gateway, budget gate, ledger, mock adapters with simulated usage, BanterEngine | Anthropic adapter, faster-whisper adapter, Deepgram adapter |
| Inputs | ScenarioPlayer (scripted GTA session timeline), "Say" box (type what you'd say), optional real mic level meter only | Real speech-to-text, real OBS screenshots, real vision |
| OBS | Browser-source overlay served at localhost (works in real OBS today); obs-websocket client with a Mock OBS; replay-buffer "mark clip" against Mock OBS | Live screenshot capture |
| Sessions | Start / pause / resume / end; session list; transcript + chat log + events persisted | |
| Memory | Full SQLite schema; retrieval into the BanterEngine and Director; post-session consolidation via mock; Memory screen to browse, edit, forget | LLM consolidation |
| Review | Talk ratio, silence map, repetition, question-response matching, reaction heat, clip list, all computed locally; written notes from a template in Phase 1 | LLM-written notes |
| Budget | Everything in A3, with simulated costs | Real costs |
| Settings | Providers/models (config editor), budget, language mix, OBS connection, mic device, overlay style | Secrets in Credential Manager (stub present) |

---

## Part C — Project structure

New repository `chatterbox` (recommended) or `chatterbox/` here. Layout:

```
chatterbox/
├─ README.md
├─ pyproject.toml                 # engine package + dev tools (ruff, pytest)
├─ config/
│  ├─ config.yaml                 # role routing, budget, director defaults
│  ├─ pricing.yaml                # per-model prices with verified_on + source
│  └─ personas/                   # one YAML per persona (voice bible + banks ref)
│     ├─ ghost_of_tony.yaml  dee_dee.yaml  chuy_505.yaml
│     ├─ gta_nerd_marcus.yaml  quiet_ray.yaml  nessa_og.yaml
│     └─ banks/                   # line banks, one YAML per persona
├─ scenarios/
│  └─ gta_wall_session.json       # scripted session: speech segments + scene events + timing
├─ engine/                        # Python 3.12, asyncio
│  ├─ app.py                      # FastAPI app: REST + WebSocket, serves built UI + overlay
│  ├─ main.py                     # entry: start engine, open pywebview window, tray
│  ├─ bus.py                      # typed event bus (speech, scene, loudness, silence, user)
│  ├─ director/
│  │  ├─ director.py              # loop: events → salience → selection → beats → schedule
│  │  ├─ salience.py              # local scoring rules
│  │  ├─ pacing.py                # delays, caps, silence policy, cooldowns
│  │  ├─ selection.py             # who reacts (interest × activity × recency × chance)
│  │  ├─ antirepeat.py            # similarity + phrase cooldowns
│  │  └─ governor.py              # cost tiers, one step per minute
│  ├─ personas/
│  │  ├─ model.py                 # Persona dataclass, loader, validation
│  │  └─ banter.py                # BanterEngine: banks, slot-fill, callbacks, bits, jokes
│  ├─ providers/
│  │  ├─ base.py                  # LLMProvider, VisionProvider, STTProvider, EmbeddingProvider
│  │  ├─ types.py                 # ChatRequest/Response, Usage, SceneState, Transcript
│  │  ├─ registry.py              # config → adapters, capability + pricing checks, hot reload
│  │  ├─ gateway.py               # the only caller of adapters; reserve → call → settle
│  │  ├─ mock_llm.py              # BanterEngine-backed + scripted; simulated usage
│  │  ├─ mock_vision.py           # scene events from scenario; simulated usage
│  │  ├─ mock_stt.py              # scenario speech + "Say" box
│  │  └─ local_heuristics.py      # loudness, frame-diff stubs (real in Phase 2)
│  ├─ budget/
│  │  ├─ pricing.py               # estimate + price usage from pricing.yaml
│  │  ├─ ledger.py                # spend_ledger table, reservations, settlement, recovery
│  │  └─ gate.py                  # BudgetGate: reserve/settle, thresholds, BudgetExceeded
│  ├─ memory/
│  │  ├─ schema.sql               # tables below
│  │  ├─ store.py                 # SQLite + FTS5 access
│  │  ├─ retrieval.py             # what goes into a beat: facts, jokes, relationships
│  │  └─ consolidate.py           # end-of-session pass (mock in Phase 1)
│  ├─ sessions/
│  │  ├─ manager.py               # lifecycle, persistence, clip markers
│  │  └─ scenario_player.py       # replays scenarios/*.json onto the bus at real or fast speed
│  ├─ obs/
│  │  ├─ client.py                # obsws-python wrapper (connect, screenshot, replay save)
│  │  └─ mock_obs.py              # same interface, fake scenes and screenshots
│  ├─ review/
│  │  └─ analytics.py             # talk ratio, silences, repetition, Q&A matching, heat, clips
│  └─ settings/
│     ├─ config.py                # load/validate/save config.yaml, change events
│     └─ secrets.py               # keyring wrapper (Windows Credential Manager); stub ok
├─ ui/                            # React + Vite + Tailwind (TypeScript)
│  ├─ src/
│  │  ├─ app/                     # shell, nav, WebSocket client, state store
│  │  ├─ screens/  Live  Cast  Memory  Sessions  Review  Settings
│  │  ├─ overlay/                 # /overlay route for OBS Browser Source (cards + compact)
│  │  └─ components/              # chat list, persona card, director panel, budget bar
│  └─ index.html
├─ tests/
│  ├─ test_budget_gate.py  test_ledger_recovery.py  test_gateway_boundary.py
│  ├─ test_director_pacing.py  test_selection.py  test_antirepeat.py  test_governor.py
│  ├─ test_banter.py  test_persona_loader.py  test_memory_store.py  test_analytics.py
│  ├─ test_provider_contract.py   # same contract run against every adapter
│  └─ test_full_session.py        # scenario → session → review, budget 0 and budget normal
├─ tools/
│  ├─ cost_model.py  inspect_pc.ps1
│  └─ run_scenario.py             # headless: play a scenario, print chat, dump review
└─ docs/  01-discovery  02-cost-analysis  03-phase1-plan  (+ ADRs as decisions are made)
```

**Memory schema (SQLite):** `sessions`, `transcript_segments`, `chat_messages`, `events`, `facts` (about the streamer, with confidence and source session), `jokes` (running jokes: trigger, line, times used, last used), `moments` (clip-worthy, with reaction score), `relationships` (persona ↔ persona dynamics, persona ↔ streamer), `persona_state` (per-session mood, last spoke), `spend_ledger`, plus FTS5 virtual tables over transcript and chat. Retrieval is keyword + recency + "not used in the last N minutes". Embeddings are a later, optional column.

---

## Part D — Milestones

Each milestone ends with tests passing and something you can run.

| # | Milestone | You can… | Tests / exit criteria |
|---|---|---|---|
| M1 | Skeleton & plumbing (week 1) | Launch the desktop window; see a live page connected to the engine; config loads; ledger table exists. | Engine starts in <2 s; WebSocket round-trip; config validation errors are readable. |
| M2 | Budget & providers (week 1–2) | Watch simulated cost tick in the top bar; hit a $0.50 test cap and see the app keep running. | All budget tests (A3); import-boundary test; provider contract tests on all mocks. |
| M3 | Personas & BanterEngine (week 2–3) | Open Cast, read each voice bible, see sample lines per trigger, mute a persona. | 6 personas load; each bank ≥150 lines; anti-repeat holds over a 2-hour simulated run; Spanglish lines present for Chuy and Nessa. |
| M4 | Director & scenario (week 3–4) | Press Play on the GTA scenario and watch a believable chat unfold at real speed, with the activity / language / roast sliders changing behaviour live. | Pacing tests (no more than N msgs/min at each level; ≥30% of events produce zero messages at medium; silence nudge cooldown honoured). |
| M5 | OBS overlay & sessions (week 4) | Add `http://127.0.0.1:PORT/overlay` as a Browser Source in real OBS and see the chat; start/pause/end sessions; mark a clip (Mock OBS logs the replay-save call). | Overlay renders transparent in a Chromium browser source; session persists and reloads. |
| M6 | Memory (week 5) | Run the scenario twice on consecutive "days" and see a callback to yesterday's crash; browse and delete a memory. | Consolidation writes facts/jokes/moments; retrieval surfaces them within budget; forget removes everywhere. |
| M7 | Review & polish (week 6) | End a session and read the review screen with real metrics from the simulated session. | Analytics tests on a fixture transcript; full-session test at budget 0 and budget normal; README quick start works on a clean Windows machine. |

Weeks are working estimates, not promises; each milestone is reviewed with you before the next starts.

---

## Part E — Mock design (so the swap is real later)

- **ScenarioPlayer** replays `scenarios/*.json`: timestamped speech segments (what you say, in English/Spanish/Spanglish), scene events (location, crash, death, wanted level, menu, idle), loudness spikes. Plays at 1× for feel or 20× for tests.
- **MockSTT** emits the scenario's speech as transcript segments with realistic partial/final timing; the "Say" box injects ad-hoc lines so you can talk to chat by typing.
- **MockVision** emits scene states on the scenario's schedule and reports a simulated 460-token image + 90-token output per call, so vision cost is visible and governed.
- **MockLLM** answers chat beats from the BanterEngine, plus a scripted-response mode used by tests; it reports simulated usage that matches the cost model's per-call assumptions, so the top-bar $/hour in Phase 1 is a faithful preview of Phase 2's real number.
- **MockOBS** implements the same interface as the real client: scenes, a fake screenshot (solid frame with text), replay-buffer save.
- Every mock has a `latency_ms` option so timing feels right and tests can zero it.

---

## Part F — Dependencies (deliberately short)

Engine: `fastapi`, `uvicorn`, `pydantic`, `pyyaml`, `pywebview`, `pystray`, `keyring`, `obsws-python`, `sounddevice` (mic meter only), stdlib `sqlite3`. Dev: `pytest`, `pytest-asyncio`, `ruff`. UI: `react`, `vite`, `tailwindcss`, `zustand`. Nothing that downloads a model, nothing that needs a key. Phase 2 adds `anthropic` and `faster-whisper` only when you say go.

---

## Part G — Decisions and assumptions

1. **Repo:** I recommend a new `chatterbox` repository; this static-sites repo is the wrong home for an application. Say the word and I will create it (or keep going under `chatterbox/` here).
2. **PC report** still needed before Phase 2 (local Whisper sizing). Not needed for Phase 1.
3. **Default budgets:** $25/month, $2/session, governor auto. Mock mode uses the same defaults with simulated dollars.
4. **Groq** stays flagged unverified; nothing routes to it. All other vendor prices were verified on 2026-12-19 and carry that date in `pricing.yaml`.
5. **Start order:** M1 → M2 first, because the budget gate and gateway shape every later module.
