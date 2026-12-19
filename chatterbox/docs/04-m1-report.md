# M1 report: plumbing

Date: 2026-12-19. Status: complete, awaiting review before M2.

## What M1 delivers

- **Engine process** (`engine/`): FastAPI + uvicorn on `127.0.0.1:8711`, single worker, loopback only
  (config refuses any non-loopback host).
- **Event bus** (`engine/bus.py`): async publish/subscribe with exact, prefix (`speech.*`) and wildcard
  patterns, thread-safe publishing from audio/OBS threads later, bounded history, failing handlers isolated.
- **Config** (`engine/settings/config.py`, `config/config.yaml`): pydantic-validated, hot-updatable via
  `PUT /api/config`, atomic save, listeners notified on change. Every AI role must be routed or the config
  is rejected. Defaults: **$25.00/month, $2.00/session**, soft warning at 80 %, all six roles on `mock`.
- **Pricing table** (`config/pricing.yaml`): per-model prices with `verified` / `verified_on` / `source`.
  Enforcement of the verified flag lands in M2 with the provider registry.
- **SQLite store** (`engine/memory/`): full Phase 1 schema (sessions, transcript, chat, events, facts, jokes,
  moments, relationships, persona state, settings log, **spend_ledger**) with FTS5 search on transcript
  and chat. WAL mode. Data lives under `%LOCALAPPDATA%\CHATTERBOX` (or `CHATTERBOX_DATA_DIR`).
- **Spend ledger** (`engine/budget/ledger.py`): rows are `reserved | settled | failed | local`; reserved
  rows count at their estimate, failed rows never count. The ledger records **API spend only**; there is
  no electricity column by design (tested).
- **HTTP/WS API**: `/api/health`, `/api/status`, `/api/config` (GET/PUT), `/api/events`, `/ws`
  (hello, ping, status, `say` = typed stand-in for speech). Serves the built UI with SPA fallback so
  `/overlay` resolves for the OBS Browser Source.
- **Desktop entry point** (`engine/main.py`): `--headless` for server only, otherwise a pywebview window
  (optional dependency; not installed in the cloud container).
- **UI shell** (`ui/`): React 19 + Vite 7 + Tailwind 4; connection pill with reconnect/backoff,
  live event log, role routing panel, cost panel ("API spend only. Electricity is shown separately and
  never budgeted."). Build output is 248 KB.

## Test results

```
17 passed, 1 warning in 0.37s
```

| File | Tests | Covers |
|---|---|---|
| `tests/test_config.py` | 5 | defaults $25/$2, roles all mock, non-loopback host rejected, invalid patch rejected and not persisted, listener + persistence |
| `tests/test_bus.py` | 4 | exact/prefix/wildcard subscriptions, unsubscribe, handler exception isolation, history |
| `tests/test_store_and_ledger.py` | 4 | schema creates all expected tables and FTS, ledger sums (reserved counts, failed excluded), session/simulated filters, no electricity column |
| `tests/test_api.py` | 4 | health, status (mode mock, data dir honored), config round trip incl. 422, WebSocket hello/ping/say → `speech.final`, startup under 2 s |

The one warning is Starlette's deprecation note about `httpx` in its TestClient. It is in the test
harness, not our code.

Lint: `ruff check` and `ruff format --check` clean. TypeScript: `tsc --noEmit` clean.

## Live checks (headless engine, cloud Linux container)

| Check | Result |
|---|---|
| `GET /api/health` | `{"ok": true, "version": "0.1.0"}` |
| `GET /api/status` | `mode: mock`, `ledger_rows: 0`, budget 25.00 / 2.00 |
| `GET /` | 200, built UI |
| `GET /overlay` | 200 (SPA fallback) |
| Browser round trip | typed line → WS → bus → `speech.final` rendered in UI, no console errors |
| Idle CPU (20 s window, one client connected) | 0.20 % of one core |
| Idle memory | ~50 MB RSS |
| Engine log | no tracebacks |

![M1 live UI](images/m1-live.png)

## Resource footprint notes (GTA + OBS requirement)

The engine is event-driven: no polling loops, no timers, no background work when nothing happens. The UI
WebSocket only pushes events. In Phase 2, audio capture and local Whisper will be the first real
consumers of CPU, and both are designed to be switchable off from the Director panel.

## Known limitations at M1

- `spent_session_usd` / `spent_month_usd` in `/api/status` are placeholders (0.0). M2 wires them to the
  ledger through the budget gate.
- No personalities, Director or overlay content yet (M3–M5).
- Desktop window not exercised in the cloud container (no display); headless path verified.

## Next: M2

Pricing loader with verified-flag enforcement, provider interfaces and registry, `BudgetGate`
(reserve → call → settle, crash recovery), `ProviderGateway` as the only call path, mock providers with
simulated usage, import-boundary test, real spend figures in status. Stop for review after M2.
