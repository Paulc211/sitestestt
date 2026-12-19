# CHATTERBOX

AI-powered simulated livestream audience for Windows. **Phase 1 is mock-only:** no API keys,
no paid calls, no model downloads. The architecture is real; the AI providers are stand-ins.

## Layout

| Path | What |
|---|---|
| `engine/` | Python engine: event bus, config, SQLite store, spend ledger, provider gateway, personas and BanterEngine, chat service, FastAPI server, desktop entry point |
| `ui/` | React + Vite + Tailwind desktop UI and OBS overlay (served by the engine) |
| `config/config.yaml` | Role routing, budgets, Director defaults. Hot-reloaded. |
| `config/pricing.yaml` | Per-model prices with verification status |
| `config/personas/` | Voice bibles (`<id>.yaml`), line banks (`banks/<id>.yaml`) and bits (`bits.yaml`). Edit to change a persona. |
| `tests/` | pytest suite (run before every milestone review) |
| `docs/` | `01` discovery, `02` cost analysis, `03` Phase 1 plan, `04` M1 report, `05` M2 report, `06` M3 report |
| `tools/` | `cost_model.py`, `inspect_pc.ps1` |
| `mockup/` | Source of the UI mockup canvas |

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

## Local API security

The engine listens on loopback only. Reads are open to local clients (the OBS overlay needs no
secret). Writes need the per-launch token: `GET /api/token` from the UI, or read
`engine.token` in the data dir. Requests with a foreign `Host` or `Origin` are refused. With
`app.network_guard: true` the process cannot open any non-loopback connection outside the provider
gateway. Running the Vite dev server? Add `http://localhost:5173` to `app.dev_origins`.

## Resource footprint

The engine is a single process on loopback that does nothing until an event arrives. Measured in M2
(see `docs/05-m2-report.md`): idle CPU 0.13% of one core, 49 MB RSS. M3 added a 2 s chat tick
loop: idle CPU 2% of one core, 55 MB RSS (`docs/06-m3-report.md` section 6); M4 makes the tick
adaptive. Everything so far was run on Linux; the M2 report lists what still needs checking on
Windows.
