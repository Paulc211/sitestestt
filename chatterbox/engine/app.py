"""FastAPI application: REST for settings/status/budget, WebSocket for live events, static UI + overlay."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from engine import __version__
from engine.budget.gate import BudgetGate
from engine.budget.ledger import Ledger
from engine.bus import Event, EventBus
from engine.chat.service import ChatService
from engine.director.clock import StreamClock
from engine.inputs.scenario_player import ScenarioError, ScenarioPlayer, list_scenarios
from engine.memory.store import MemoryStore
from engine.paths import DEFAULT_CONFIG, DEFAULT_PRICING, UI_DIST, data_dir
from engine.personas.banter import Context
from engine.personas.model import PERSONAS_DIR, TRIGGERS, load_cast
from engine.providers.gateway import ProviderGateway
from engine.providers.pricing import PricingTable
from engine.providers.registry import ProviderRegistry
from engine.safety import netguard
from engine.security import (
    MAX_WS_MESSAGE_BYTES,
    SecurityMiddleware,
    SecurityPolicy,
    new_token,
    write_token_file,
)
from engine.sessions import SessionManager
from engine.settings.config import ConfigManager

log = logging.getLogger(__name__)


class Engine:
    """Owns the long-lived objects. One per process."""

    def __init__(
        self, config_path: Path | str = DEFAULT_CONFIG, pricing_path: Path | str = DEFAULT_PRICING
    ) -> None:
        self.started_at = time.time()
        self.config_mgr = ConfigManager(config_path)
        cfg = self.config_mgr.config
        self.data_dir = data_dir(cfg.app.data_dir)
        self.bus = EventBus()
        self.store = MemoryStore(self.data_dir / "chatterbox.db")
        self.ledger = Ledger(self.store)
        self.sessions = SessionManager(self.store, self.bus)
        self.pricing = PricingTable(pricing_path, allow_unverified=cfg.budget.allow_unverified_pricing)
        self.registry = ProviderRegistry()
        self.gate = BudgetGate(self.ledger, self.config_mgr, self.bus)
        self.gateway = ProviderGateway(self.registry, self.pricing, self.gate, self.config_mgr, self.bus)
        self.cast = load_cast(PERSONAS_DIR)
        self.clock = StreamClock()  # stream time: runs faster when a scenario plays faster
        self.chat = ChatService(
            self.bus, self.gateway, self.gate, self.sessions, self.cast, self.store, clock=self.clock
        )
        self.chat.apply_config(cfg)
        self.player = ScenarioPlayer(self.bus, self.clock)
        self.token = new_token()
        write_token_file(self.data_dir / "engine.token", self.token)
        self.policy = SecurityPolicy(
            cfg.app.host, cfg.app.port, cfg.app.dev_origins, cfg.app.require_token, self.token
        )
        self.clients: set[WebSocket] = set()
        self.authed: set[WebSocket] = set()
        self.recovered: list[str] = []
        self.config_mgr.on_change(self._on_config_change)

    # -- config -------------------------------------------------------
    def _on_config_change(self, old: Any, new: Any, patch: dict[str, Any]) -> None:
        self.pricing.allow_unverified = new.budget.allow_unverified_pricing
        self.chat.apply_config(new)
        if self.bus._loop is not None:
            self.bus.publish_threadsafe("config.changed", patch=patch)

    # -- status -------------------------------------------------------
    def status(self) -> dict[str, Any]:
        cfg = self.config_mgr.config
        snap = self.gate.snapshot(self.sessions.current_id)
        return {
            "version": __version__,
            "uptime_s": round(time.time() - self.started_at, 1),
            "data_dir": str(self.data_dir),
            "mode": "mock" if all(r.provider in ("mock", "local") for r in cfg.roles.values()) else "mixed",
            "roles": {k: f"{v.provider}/{v.model}" for k, v in cfg.roles.items()},
            "providers_available": self.registry.available(),
            "session": self.sessions.info(),
            "budget": snap.to_json(),
            "electricity": {  # estimate only, never budgeted, never in the ledger
                "note": "Local processing electricity is an estimate shown for transparency; it is not API spend.",
                "est_usd_per_hour": 0.02,
            },
            "network_guard": netguard.installed(),
            "clients": len(self.clients),
            "ledger_rows": self.ledger.count(),
            "recovered_reservations": len(self.recovered),
            "chat": {
                "provider_replies": self.chat.provider_replies,
                "local_replies": self.chat.local_replies,
            },
            "cast": {
                p.id: {"handle": p.handle, "color": p.color, "enabled": p.enabled, "activity": p.activity}
                for p in self.cast
            },
            "director": {
                "activity": cfg.director.activity,
                "language_mix": cfg.director.language_mix,
                "roast_level": cfg.director.roast_level,
                "pace_cap_per_min": self.chat.director.pace_cap(),
                "busyness": round(self.chat.director.busyness(), 2),
                "heat": round(self.chat.room.heat, 2),
                "msgs_per_min": self.chat.room.msgs_per_min(),
                "beats": self.chat.beats,
                "last_moment": self.chat.director.moments[-1] if self.chat.director.moments else None,
            },
            "scenario": self.player.info(),
        }

    def cast_payload(self) -> list[dict[str, Any]]:
        stats = self.chat.persona_stats()
        out = []
        for p in self.cast:
            d = p.public()
            d["session"] = stats.get(p.id, {"last_spoke_at": None, "messages": 0})
            out.append(d)
        return out

    # -- websocket fan-out -------------------------------------------
    async def broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        text = json.dumps(payload)
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self.clients.discard(ws)
            self.authed.discard(ws)


def create_app(
    config_path: Path | str = DEFAULT_CONFIG, pricing_path: Path | str = DEFAULT_PRICING
) -> FastAPI:
    engine = Engine(config_path, pricing_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if engine.config_mgr.config.app.network_guard:
            netguard.install()
        engine.bus.bind_loop(asyncio.get_running_loop())
        engine.bus.subscribe("*", lambda ev: engine.broadcast(ev.to_json()))
        engine.recovered = engine.gate.recover()
        engine.sessions.start(engine.config_mgr.config.model_dump(mode="json"))
        ticker = asyncio.create_task(engine.chat.run_ticks())
        await engine.bus.publish("engine.started", version=__version__, session=engine.sessions.current_id)
        log.info("engine ready in %.0f ms", (time.time() - engine.started_at) * 1000)
        yield
        ticker.cancel()
        await engine.player.stop()
        await engine.bus.publish("engine.stopping")
        await engine.chat.drain()
        engine.sessions.end()
        engine.store.close()

    app = FastAPI(title="CHATTERBOX engine", version=__version__, lifespan=lifespan)
    app.state.engine = engine
    app.add_middleware(SecurityMiddleware, policy=engine.policy)

    # -- REST ----------------------------------------------------------
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/token")
    async def token() -> dict[str, Any]:
        # Readable only by same-origin pages and local processes (no CORS headers are ever sent).
        return {"token": engine.token}

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        return engine.status()

    @app.get("/api/budget")
    async def budget() -> dict[str, Any]:
        return engine.gate.snapshot(engine.sessions.current_id).to_json()

    @app.get("/api/ledger")
    async def ledger(n: int = 100, status: str | None = None) -> list[dict[str, Any]]:
        return engine.ledger.rows(status=status, limit=min(max(n, 1), 1000))

    @app.post("/api/ledger/{row_id}/reconcile")
    async def reconcile(row_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Confirm an `unknown` row from real usage or a bill. {"usd": 0.0123, "note": "..."}"""
        try:
            usd = float(body.get("usd", 0.0))
        except (TypeError, ValueError) as e:
            raise HTTPException(422, "usd must be a number") from e
        if usd < 0:
            raise HTTPException(422, "usd must be >= 0")
        if not engine.gate.reconcile(row_id, usd, str(body.get("note", "reconciled manually"))):
            raise HTTPException(409, "row is not in unknown state")
        return engine.ledger.get(row_id) or {}

    @app.post("/api/session/new")
    async def new_session(body: dict[str, Any] | None = None) -> dict[str, Any]:
        engine.sessions.start(engine.config_mgr.config.model_dump(mode="json"), game=(body or {}).get("game"))
        return engine.sessions.info()

    # -- cast ------------------------------------------------------------
    @app.get("/api/cast")
    async def cast() -> list[dict[str, Any]]:
        return engine.cast_payload()

    @app.get("/api/cast/triggers")
    async def cast_triggers() -> list[str]:
        return list(TRIGGERS)

    @app.get("/api/cast/{pid}")
    async def cast_one(pid: str, bank: bool = False) -> dict[str, Any]:
        if pid not in engine.cast.personas:
            raise HTTPException(404, "no such persona")
        p = engine.cast.get(pid)
        d = p.public()
        d["session"] = engine.chat.persona_stats().get(pid, {"last_spoke_at": None, "messages": 0})
        if bank:
            d["bank"] = [ln.model_dump() for ln in p.bank]
        return d

    @app.get("/api/cast/{pid}/sample")
    async def cast_sample(pid: str, trigger: str = "crash", n: int = 5) -> dict[str, Any]:
        if pid not in engine.cast.personas:
            raise HTTPException(404, "no such persona")
        if trigger not in TRIGGERS:
            raise HTTPException(422, f"unknown trigger; one of {', '.join(TRIGGERS)}")
        cfg = engine.config_mgr.config
        ctx = Context(
            name=cfg.profile.nickname,
            game=cfg.profile.game,
            car="Sultan",
            place="Vinewood",
            crashes=3,
            said="I'm actually cracked at this",
            minutes=4,
            other="Chuy_505",
        )
        lines = engine.chat.banter.sample(engine.cast.get(pid), trigger, min(max(n, 1), 20), ctx)
        return {"persona_id": pid, "trigger": trigger, "lines": lines}

    @app.put("/api/cast/{pid}")
    async def cast_update(pid: str, body: dict[str, Any]) -> dict[str, Any]:
        """Mute/unmute or set activity. Persisted as a config override; the voice bible itself is untouched."""
        if pid not in engine.cast.personas:
            raise HTTPException(404, "no such persona")
        patch = {k: body[k] for k in ("enabled", "activity") if k in body}
        if not patch:
            raise HTTPException(422, "nothing to change: send enabled and/or activity")
        try:
            engine.config_mgr.update({"cast": {"overrides": {pid: patch}}})
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=json.loads(e.json())) from e
        await engine.bus.publish("cast.changed", persona_id=pid, **patch)
        return engine.cast.get(pid).public()

    @app.get("/api/chat")
    async def chat_recent(n: int = 50) -> list[dict[str, Any]]:
        return engine.chat.recent(min(max(n, 1), 500))

    @app.get("/api/room")
    async def room() -> dict[str, Any]:
        """What the Director sees: room state, pacing, recent notes and key moments."""
        return engine.chat.director.snapshot()

    # -- scenario player (Phase 1 stand-in for mic + vision) ------------
    @app.get("/api/scenarios")
    async def scenarios() -> list[dict[str, Any]]:
        return list_scenarios(engine.player.folder)

    @app.get("/api/scenario")
    async def scenario_state() -> dict[str, Any]:
        return engine.player.info()

    @app.post("/api/scenario/play")
    async def scenario_play(body: dict[str, Any]) -> dict[str, Any]:
        try:
            speed = float(body.get("speed", 1.0))
        except (TypeError, ValueError) as e:
            raise HTTPException(422, "speed must be a number") from e
        try:
            return await engine.player.play(str(body.get("id", "")), speed)
        except ScenarioError as e:
            raise HTTPException(404, str(e)) from e

    @app.post("/api/scenario/pause")
    async def scenario_pause() -> dict[str, Any]:
        return await engine.player.pause()

    @app.post("/api/scenario/resume")
    async def scenario_resume() -> dict[str, Any]:
        return await engine.player.resume()

    @app.post("/api/scenario/speed")
    async def scenario_speed(body: dict[str, Any]) -> dict[str, Any]:
        try:
            return await engine.player.set_speed(float(body.get("speed", 1.0)))
        except (TypeError, ValueError) as e:
            raise HTTPException(422, "speed must be a number") from e

    @app.post("/api/scenario/stop")
    async def scenario_stop() -> dict[str, Any]:
        return await engine.player.stop()

    @app.get("/api/config")
    async def get_config() -> dict[str, Any]:
        return engine.config_mgr.config.model_dump(mode="json")

    @app.put("/api/config")
    async def put_config(patch: dict[str, Any]) -> dict[str, Any]:
        try:
            new = engine.config_mgr.update(patch)
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=json.loads(e.json())) from e
        return new.model_dump(mode="json")

    @app.get("/api/events")
    async def events(n: int = 100) -> list[dict[str, Any]]:
        return [e.to_json() for e in engine.bus.history(n)]

    # -- WebSocket -----------------------------------------------------
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        engine.clients.add(ws)
        try:
            await ws.send_text(
                json.dumps({"type": "hello", "data": engine.status(), "ts": time.time(), "source": "engine"})
            )
            while True:
                raw = await ws.receive_text()
                if len(raw) > MAX_WS_MESSAGE_BYTES:
                    await ws.send_text(
                        json.dumps({"type": "error", "data": {"message": "message too large"}})
                    )
                    continue
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    await ws.send_text(json.dumps({"type": "error", "data": {"message": "invalid JSON"}}))
                    continue
                await handle_client_message(engine, ws, msg if isinstance(msg, dict) else {})
        except WebSocketDisconnect:
            pass
        finally:
            engine.clients.discard(ws)
            engine.authed.discard(ws)

    # -- static UI + overlay ------------------------------------------
    if UI_DIST.exists():
        app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

        @app.get("/{full_path:path}")
        async def spa(full_path: str):
            candidate = UI_DIST / full_path
            if full_path and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(UI_DIST / "index.html")
    else:

        @app.get("/")
        async def no_ui() -> JSONResponse:
            return JSONResponse(
                {"message": "UI not built. Run `npm run build` in ui/ or use the API at /api/status."}
            )

    return app


READ_ONLY_WS = {"ping", "status", "auth"}


async def handle_client_message(engine: Engine, ws: WebSocket, msg: dict[str, Any]) -> None:
    kind = msg.get("type")
    if kind == "ping":
        await ws.send_text(json.dumps({"type": "pong", "ts": time.time()}))
        return
    if kind == "status":
        await ws.send_text(json.dumps({"type": "status", "data": engine.status(), "ts": time.time()}))
        return
    if kind == "auth":
        if engine.policy.token_ok(str(msg.get("token", ""))):
            engine.authed.add(ws)
            await ws.send_text(json.dumps({"type": "auth", "data": {"ok": True}}))
        else:
            await ws.send_text(json.dumps({"type": "auth", "data": {"ok": False}}))
        return
    # Everything below changes engine state: the client must have authenticated.
    if engine.policy.require_token and ws not in engine.authed:
        await ws.send_text(
            json.dumps({"type": "error", "data": {"message": "not authenticated", "code": 401}})
        )
        return
    if kind == "say":
        text = str(msg.get("text", "")).strip()[:2000]
        if text:
            # Typed speech: the Phase 1 stand-in for the microphone. Flows through the bus like real STT.
            await engine.bus.publish(
                Event(type="speech.final", data={"text": text, "language": "auto"}, source="typed")
            )
    else:
        await ws.send_text(
            json.dumps({"type": "error", "data": {"message": f"unknown message type {kind!r}"}})
        )
