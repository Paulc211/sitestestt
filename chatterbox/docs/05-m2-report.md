# M2 report: budget gate and providers

Date: 2026-12-19. Status: complete, awaiting review before M3. Phase 1 rules held: mock providers
only, no API keys, no paid calls, no real provider requests, no model downloads.

## 1. The reservation and settlement flow, in plain English

Every call to an AI model goes through one door, the **ProviderGateway**. Nothing else in the
engine is allowed to talk to a provider (section 5 explains how that is enforced).

1. **Estimate.** The gateway looks up the model's verified price and works out the most the call
   could cost: the prompt it is about to send plus the full output allowance. The estimate is
   deliberately on the high side.
2. **Reserve.** The **BudgetGate** adds that estimate to everything already spent or reserved this
   month and this session. If either total would go over its limit, the call is refused with
   `BudgetExceeded` and nothing is sent. Otherwise a `reserved` row goes into the ledger. The check
   and the write happen inside one SQLite write transaction, so two calls racing for the last cent
   cannot both win, even from different threads or different processes.
3. **Call.** The provider is called with a timeout, inside the network-guard scope.
4. **Finish the row, exactly once, in one of three ways:**
   - **Settle.** The provider answered. The row becomes `settled` with the real cost, which is
     usually below the estimate. The difference is immediately available again.
   - **Release.** The request definitely never reached the provider (no adapter, unverified price,
     refused before anything was sent). The row becomes `failed` with cost 0 and stops counting.
   - **Hold.** The outcome is unknown: a timeout, a connection that dropped mid-call, a cancel
     during shutdown, or any unexpected error. The row becomes `unknown` and **keeps counting at its
     estimate**. Unknown is never treated as free.
5. **Reconcile.** An `unknown` row stays held until real usage or a bill confirms the amount.
   `POST /api/ledger/{id}/reconcile` with the confirmed figure (0 if the provider shows no charge)
   turns it into `settled`. Phase 2 can automate this from provider usage pages.
6. **Recover.** If the engine process dies mid-call it leaves a `reserved` row behind. On the next
   start the gate moves every reservation left by another process to `unknown`, publishes
   `budget.recovered`, and the money stays counted until reconciled.

Simulated (mock) spend takes exactly this path, priced like the real model it stands in for, so the
gate is exercised end to end in Phase 1. `budget.count_simulated` (default true) decides whether it
counts against the limits. Local providers (future on-device Whisper) write a `local` row with cost 0
and reserve nothing; electricity is never written to the ledger.

When the gate refuses a call, the chat service answers from a free local line bank instead, so an
exhausted budget never silences the audience.

## 2. Important files

| File | Purpose |
|---|---|
| `engine/budget/gate.py` | BudgetGate: reserve, settle, release, hold_unknown, reconcile, recover, snapshot, warning and exceeded events |
| `engine/budget/ledger.py` | Ledger rows and sums; new `unknown` status, `pid`, `updated_ts`, `note` columns; orphan lookup |
| `engine/budget/governor.py` | Remaining budget to tier (default, lean, lowcost, silent) |
| `engine/providers/gateway.py` | The single call path: estimate, reserve, call with timeout inside the network guard, classify the outcome |
| `engine/providers/base.py` | Request, Response, Usage; `ProviderNotReached` (free) vs `ProviderOutcomeUnknown` (held) |
| `engine/providers/pricing.py` | Pricing table; refuses unverified prices unless `budget.allow_unverified_pricing` |
| `engine/providers/mock.py` | Mock and local providers with failure injection (`fail_not_reached`, `fail_unknown`, `fail_unexpected`, `hang`) |
| `engine/providers/registry.py` | Role to provider resolution; Phase 1 registers only `mock` and `local` |
| `engine/safety/netguard.py` | Blocks every non-loopback socket connect outside the gateway scope |
| `engine/security.py` | Host and Origin checks, per-launch token, hardening headers, size caps |
| `engine/sessions.py` | Current stream session (scope of the per-session budget) |
| `engine/chat/service.py` | M2 reply loop: gateway or local fallback, never blocks the bus |
| `engine/app.py` | Wires everything; new endpoints `/api/token`, `/api/budget`, `/api/ledger`, `/api/ledger/{id}/reconcile`, `/api/session/new` |
| `engine/memory/schema.sql`, `store.py` | Ledger columns and an idempotent column migration |
| `engine/main.py` | Waits on uvicorn's own `started` flag; no HTTP client import |
| `engine/settings/config.py` | `resolve_user_config`: the shipped config is copied to the data dir on first run and the engine edits the copy, never the shipped file (found by the live test, which had overwritten the repo config) |
| `config/config.yaml` | New: `app.dev_origins`, `app.network_guard`, `app.require_token`, `budget.count_simulated`, `budget.call_timeout_s` |
| `ui/src/app/ws.ts`, `ui/src/App.tsx` | Token fetch and WebSocket auth, chat view, budget panel (spent, remaining, tier, in flight, unknown, denied) |

## 3. Test results

```
65 passed, 1 warning in 1.7s      ruff clean      tsc clean
```

| File | Tests | Covers |
|---|---|---|
| `test_gate.py` | 8 | the four verbs, no double-apply, session vs month limits, actual above estimate, recovery of orphaned rows, month window and reset day, warning and exceeded events (rate limited), `count_simulated` off |
| `test_gateway.py` | 10 | settle at actual, not-reached is free, unknown and unexpected errors hold, timeout then reconcile, cancel mid-call, exceeded makes no call, paid provider without adapter is a free failure, unverified price refused, local costs nothing |
| `test_gate_concurrency.py` | 4 | 16 threads racing (exactly 100 of 640 win, sum equals the limit), 300 async gateway calls near the limit (never over, no stuck reservations), 5 concurrent timeouts each held, **4 processes against one database reserve exactly the budget** |
| `test_crash_recovery.py` | 2 | a child process reserves then hard-exits; restart holds it as unknown, month total keeps it, session total resets, reconcile releases it; spend persists across restart |
| `test_isolation.py` | 7 | no SDK or HTTP client import anywhere in the engine, only gateway/registry/app touch provider classes, only netguard uses `socket`, registry has no paid providers, guard blocks sync and asyncio connects, allows loopback and the gateway scope |
| `test_security.py` | 9 | foreign Host refused (DNS rebinding), foreign and null Origin refused, dev origin only when configured, token required for writes, WebSocket controls need auth, token file private and rotated per launch, hardening headers, 64 KB body cap, 16 KB message cap, `require_token` off is explicit, non-loopback bind refused |
| `test_budget_zero.py` | 4 | monthly 0 and session 0: five replies all local, nothing attempted, config and session endpoints still work; budget runs out mid-session: first reply from the model, the rest local, one `budget.exceeded` event; budget restored by config change without restart |
| `test_pricing.py` | 3 | mock models priced like the real ones and verified, cost math, unverified refused unless allowed |
| `test_api.py`, `test_config.py`, `test_bus.py`, `test_store_and_ledger.py` | 18 | M1 coverage, updated for auth and the budgeted reply; new: the shipped config is never written to |

The warning is Starlette's deprecation note about `httpx` in its test client, not our code. The whole
suite runs with the network guard installed, so any test that tried to reach the internet would fail.

## 4. Live checks (headless engine, cloud Linux container)

| Check | Result |
|---|---|
| Idle CPU over 15 s | 0.13 % of one core |
| Idle memory | 49 MB RSS |
| `GET /api/status` from loopback | 200 |
| Same request with `Host: evil.example` | 403 |
| `PUT /api/config` without token | 401 |
| `GET /api/token` with a foreign `Origin` | 403 |
| HTML shell | `Content-Security-Policy` with `frame-ancestors 'none'`, `nosniff` |
| Browser session | 3 typed lines answered by the mock model (settled at $0.000006 to $0.000009 each, estimates $0.0000314), then `session_usd` set to 0 live, 2 more lines answered locally, tier `silent`, no console errors |

![M2 live UI](images/m2-live.png)

## 5. Provider isolation: how a bypass is prevented

- **Static:** `test_isolation.py` parses every engine module. Any import of an AI SDK or HTTP client
  outside `engine/providers/adapters/` (reserved for Phase 2) fails the build. Only the gateway, the
  registry and `app.py` may import provider classes. Only `netguard.py` may import `socket`.
- **Runtime:** with `app.network_guard: true` (default) the engine wraps `socket.connect`. Any
  connection to a non-loopback address raises `OutboundBlocked` before a packet leaves, unless the
  call is running inside the gateway's scope. Loopback stays open for the UI and OBS.
- **Registry:** Phase 1 constructs no paid provider. Pointing a role at `anthropic` in the config is
  accepted (so the config format is final) but resolving it fails as "no adapter": a free, logged
  failure, and the chat falls back to local lines.
- **Pricing:** a model without a verified price cannot be routed to.

Limits, stated honestly: the guard is Python-level. It does not constrain child processes or native
libraries, and a new thread does not inherit the gateway scope. Phase 2 adapters must call providers
on the gateway's own task; the static test keeps SDKs out of everywhere else.

## 6. API security model

The engine binds to loopback only (config refuses anything else). Attackers are therefore web pages
in your browser and other processes on the PC.

| Threat | Control |
|---|---|
| Malicious page uses DNS rebinding to reach 127.0.0.1 | Host header must be the engine's own loopback host:port, else 403 / WebSocket closed |
| Malicious page makes cross-origin requests or a cross-site WebSocket | Origin, when present, must be the engine's own origin or a configured dev origin; `null` is refused; no CORS headers are ever sent, so a foreign page can never read a response |
| Another local process changes settings or injects speech | Mutating HTTP needs `X-Chatterbox-Token`; WebSocket control messages need a prior `auth`; the token is random per launch and saved to `engine.token` in the data dir (0600 on POSIX) |
| Clickjacking, MIME sniffing, leaking URLs | CSP with `frame-ancestors 'none'`, `nosniff`, `no-referrer`, `no-store` on `/api` |
| Oversized input | 64 KB request body cap, 16 KB WebSocket message cap, typed speech capped at 2000 characters |

Inside the trust boundary, by design: processes running as the same Windows user. They can read the
token file, exactly as they can read any of your files. This is the same model OBS uses for its
WebSocket password. Reads (`/api/status`, `/api/config`, events) are open on loopback so the OBS
overlay needs no secret.

## 7. Windows compatibility

Windows is the primary target. Everything in M1 and M2 has been run **only on Linux** (the cloud
container). Nothing in the code is Linux-specific on purpose: paths use `pathlib`, the data dir is
`%LOCALAPPDATA%\CHATTERBOX`, atomic config save uses `os.replace`, there is no `fork`, no `fcntl`, no
POSIX signals, and the tests spawn child processes with `sys.executable` so they run under Windows.

Still to verify on your PC before Phase 2:

| Item | Why it needs a real Windows run |
|---|---|
| `python -m engine.main` desktop window | pywebview needs Edge WebView2; untested here (no display) |
| Token file permissions | `chmod 0600` is a no-op on NTFS; the per-user `%LOCALAPPDATA%` ACL is what protects it. Confirm the file is not readable by other local accounts |
| Multi-process reservation test | SQLite's `BEGIN IMMEDIATE` lock works on NTFS but file locking semantics differ; `test_processes_racing_share_one_budget` should pass unchanged |
| Config hot-save while the file is open in an editor | `os.replace` fails on Windows if another program holds the file open; confirm the error message is sane |
| Network guard with the Proactor event loop | asyncio on Windows uses `ProactorEventLoop`, whose connects go through `sock.connect` as well, but this needs confirming |
| Firewall prompt | Binding to 127.0.0.1 should not trigger Windows Firewall; confirm no prompt appears |
| Idle CPU and memory | Measure alongside GTA and OBS with `tools/inspect_pc.ps1` and Task Manager |
| Path with spaces or non-ASCII user name | Data dir and token file creation |

The test suite is the acceptance check: `python -m pytest -q` on the PC should report 65 passed.

## 8. Known limitations at M2

- Reconciliation of `unknown` rows is manual (one API call). Automatic reconciliation from provider
  usage data comes with the first real adapter.
- The governor only computes a tier; the Director that acts on it is M3.
- The chat reply is one mock line per utterance with no personality yet (M3).
- Budget exhaustion is detected by the gate's refusal, not predicted; the UI shows the remaining
  amount and the count of refused calls.

## 9. Next: M3

Personas, the Director (salience, who speaks, pacing, anti-repetition) reading the governor tier,
and the BanterEngine replacing the one-line local fallback. Stop for review after M3.
