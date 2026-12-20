# CHATTERBOX

AI-powered simulated livestream audience for Windows. **Phase 1 is mock-only:** no API keys,
no paid calls, no model downloads. The architecture is real; the AI providers are stand-ins.

## Layout

| Path | What |
|---|---|
| `engine/` | Python engine: event bus, config, SQLite store, spend ledger, provider gateway, personas and BanterEngine, Director, scenario player, chat service, FastAPI server, desktop entry point |
| `ui/` | React + Vite + Tailwind desktop UI, plus the plain-TS OBS overlay page (both served by the engine) |
| `config/config.yaml` | Role routing, budgets, Director, memory and review defaults. Hot-reloaded. |
| `config/pricing.yaml` | Per-model prices with verification status |
| `config/personas/` | Voice bibles with opinions (`<id>.yaml`), line banks (`banks/<id>.yaml`), bits (`bits.yaml`) and running-joke motifs (`motifs.yaml`). Edit to change a persona. |
| `tests/` | pytest suite (run before every milestone review) |
| `docs/` | `01` discovery, `02` cost analysis, `03` Phase 1 plan, `04` to `10` milestone reports, `11` Windows/OBS validation, `adr/` decisions, `obs-setup.md` |
| `scenarios/` | Scripted sessions (speech + scene events) for the ScenarioPlayer: a normal night and a rough one for the review to compare |
| `tools/` | `cost_model.py`, `phase2_costs.py` (Phase 2 provider options priced per session and month), `inspect_pc.ps1`, `run_scenario.py` (headless scenario with pacing stats; `--nights N` for memory, `--review` for the coaching review), `windows/` PowerShell scripts for the validation phase |
| `mockup/` | Source of the UI mockup canvas |

## Quick start on the Windows PC (validation phase)

```powershell
.\tools\windows\setup.ps1 -RunTests     # venv, install, UI build (or the committed ui\dist), tests
.\tools\windows\doctor.ps1              # read-only PC inventory -> tools\windows\doctor-report.txt
.\tools\windows\validate.ps1            # automated smoke run with CPU/RSS -> tools\windows\validate-report.md
.\tools\windows\run.ps1                 # start the app (-Headless to serve only)
```

Steps, OBS checklist, microphone test and what to report: `docs/11-windows-validation.md`.

Phase 2 (real chat model and speech-to-text) is a pending decision, nothing activated: options, costs against the $2/$25 budget and the recommendation are in `docs/12-phase2-provider-decision.md`.

## Quick start (development)

Requirements: Python 3.11+, Node 20+.

```bash
cd chatterbox
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"                # engine + test tools
pip install -e ".[desktop]"            # optional: native window (pywebview), OBS client, keyring
cd ui && npm install && npm run build && cd ..
python -m engine.main                  # opens the desktop window; add --headless to serve only
```

Then open `http://127.0.0.1:8711` (headless) and, in OBS, add a Browser Source pointing at
`http://127.0.0.1:8711/overlay` (overlay content arrives in M5).

UI development with hot reload: run `python -m engine.main --headless` in one terminal and
`npm run dev` inside `ui/` in another; the dev server proxies `/api` and `/ws` to the engine.

## Tests and lint

```bash
python -m pytest -q
ruff check engine tests && ruff format --check engine tests
```

## Budgets

Defaults are `$25/month` and `$2/session` of **API spend** (`config/config.yaml`). Electricity for
local processing is an estimate shown separately in the UI and is never counted against a budget.
Every model call reserves its estimated cost before it is made and settles the real cost after; a
call whose outcome is unknown (timeout, crash) stays counted until reconciled. See
`docs/05-m2-report.md` section 1. When the budget is exhausted the audience keeps talking from a
free local line bank.

## Personas

Each audience member is a voice bible plus a line bank under `config/personas/`. The BanterEngine
picks lines per trigger, fills slots, honours the roast and language sliders and never repeats a
line within 45 minutes or anything similar within 30. Mute and activity changes from the Cast
screen are saved as `cast.overrides` in the user's config copy; the bible files are never written.
Cast API: `GET /api/cast`, `GET /api/cast/{id}`, `GET /api/cast/{id}/sample?trigger=crash`,
`PUT /api/cast/{id}` (token) with `{"enabled": false}` or `{"activity": 0.5}`, `GET /api/chat`.
See `docs/06-m3-report.md`.

## Director and scenario

The Director turns stimuli (speech, scene events, silence, a persona's message) into beats and
keeps the room within a hard cap of messages per minute per activity level (`director.pace`).
Key moments (death, win, crash streak, wanted level 3, comeback) get an extra voice and a
`moments` row. Everything runs on a stream clock so a scenario can play at 20x with consistent
timing. Press Play in the UI, or headless:

```bash
python -m tools.run_scenario --speed 20 --activity medium
```

Scene events in `scenarios/*.json` are scripted stand-ins for vision; nothing reads the screen in
Phase 1. API: `GET /api/room`, `GET /api/scenarios`, `GET /api/scenario`,
`POST /api/scenario/{play|pause|resume|speed|stop}` (token). Future audience-to-audience
conversation: `docs/adr/0001-conversation-threads.md`.

## Sessions and the OBS overlay

The app starts off air. Press **Start session** (or Play on a scenario) to go live; Pause puts the
room off air; End writes a summary. Closing the engine pauses the session and the next launch
recovers it with the same log and spend. Add `http://127.0.0.1:8711/overlay` as an OBS Browser
Source (transparent, read-only); see `docs/obs-setup.md`. **Mark clip** and strong key moments
write a moment and ask the OBS client to save the replay buffer. In Phase 1 that client is a mock:
the request is logged and nothing is saved, and the UI says so.

## Memory

Ending a session consolidates it: lore (what happened), promises (what you said you would do),
running jokes, stance clashes between personas and stats are written to the `memories` table,
and relationships are recomputed from history. The next night the Director brings a few of them
up, rationed (`memory:` in `config.yaml`), in each persona's own voice, and two personas who
disagree on a topic clash about it in a thread. The Memory screen lists, edits, forgets and
restores memories; forgetting removes a memory from the room immediately, even from a line
already planned. The consolidation also makes one `memory`-role gateway call: in Phase 1 that is
the mock provider, priced and ledgered, and nothing from its reply is written. Headless check:

```bash
python -m tools.run_scenario --nights 2 --speed 50
```

API: `GET /api/memory` (`kind`, `persona`, `q`, `forgotten`), `GET /api/memory/summary`,
`GET /api/memory/relationships`, `PUT /api/memory/{id}`, `DELETE /api/memory/{id}?hard=1`,
`POST /api/memory/{id}/restore`, `POST /api/memory/forget`, `POST /api/memory/consolidate/{sid}`
(writes need the token). Design: `docs/adr/0002-social-memory.md`, report `docs/09-m6-report.md`.

## Review and coaching

Ending a session builds its review (after memory): what made the room (the best exchanges,
quoted, with why), what fell flat (a story nobody picked up and why, a question you talked over,
how long you were away against what you said, nudges you never answered, dead air, the same crash
reacted to until the room ran dry), when it read as a conversation (a share of lines in threads,
never a count), who worked together, at most five tips with the timestamps that earned them, what
the audience will remember, and the trend against your last nights. Everything is measured from
the stored log; no model reads the lines. The `coaching` role is called once with the findings: in
Phase 1 that is the mock provider, priced and ledgered, and nothing from it is shown. Headless:

```bash
python -m tools.run_scenario --review
python -m tools.run_scenario --scenario rough_night --review
```

API: `GET /api/review` (latest, or the live session so far), `GET /api/review/{sid}` (`?format=md`
for text), `POST /api/review/{sid}/rebuild` (token), `GET /api/review/trend`. Design:
`docs/adr/0003-review-and-coaching.md`, report `docs/10-m7-report.md`.

## Local API security

The engine listens on loopback only. Reads are open to local clients (the OBS overlay needs no
secret). Writes need the per-launch token: `GET /api/token` from the UI, or read
`engine.token` in the data dir. Requests with a foreign `Host` or `Origin` are refused. With
`app.network_guard: true` the process cannot open any non-loopback connection outside the provider
gateway. Running the Vite dev server? Add `http://localhost:5173` to `app.dev_origins`.

## Resource footprint

The engine is a single process on loopback that does nothing until an event arrives. Measured in M2
(see `docs/05-m2-report.md`): idle CPU 0.13% of one core, 49 MB RSS. M3's 2 s chat tick raised
idle CPU to 2%; M4's adaptive tick brought it back to 0.2% at 53 MB RSS (`docs/07-m4-report.md`
section 5). Everything so far was run on Linux; the M2 report lists what still needs checking on
Windows.
