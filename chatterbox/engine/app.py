"""FastAPI application: REST for settings/status, WebSocket for live events, static UI + overlay."""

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
from engine.budget.ledger import Ledger
from engine.bus import Event, EventBus
from engine.memory.store import MemoryStore
from engine.paths import DEFAULT_CONFIG, UI_DIST, data_dir
from engine.settings.config import ConfigManager

log = logging.getLogger(__name__)


class Engine:
    """Owns the long-lived objects. One per process."""

    def __init__(self, config_path: Path | str = DEFAULT_CONFIG) -> None:
        self.started_at = time.time()
        self.config_mgr = ConfigManager(config_path)
        self.data_dir = data_dir(self.config_mgr.config.app.data_dir)
        self.bus = EventBus()
        self.store = MemoryStore(self.data_dir / "chatterbox.db")
        self.ledger = Ledger(self.store)
        self.clients: set[WebSocket] = set()
        self.config_mgr.on_change(self._on_config_change)

    # -- config -------------------------------------------------------
    def _on_config_change(self, old: Any, new: Any, patch: dict[str, Any]) -> None:
        if self.bus._loop is not None:
            self.bus.publish_threadsafe("config.changed", patch=patch)

    # -- status -------------------------------------------------------
    def status(self) -> dict[str, Any]:
        cfg = self.config_mgr.config
        return {
            "version": __version__,
            "uptime_s": round(time.time() - self.started_at, 1),
            "data_dir": str(self.data_dir),
            "mode": "mock" if all(r.provider == "mock" for r in cfg.roles.values()) else "mixed",
            "roles": {k: f"{v.provider}/{v.model}" for k, v in cfg.roles.items()},
            "budget": {
                "monthly_usd": cfg.budget.monthly_usd,
                "session_usd": cfg.budget.session_usd,
                "spent_month_usd": 0.0,  # real sums arrive with the BudgetGate in M2
                "spent_session_usd": 0.0,
                "note": "API spend only; electricity is reported separately and never budgeted",
            },
            "clients": len(self.clients),
            "ledger_rows": self.ledger.count(),
        }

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


def create_app(config_path: Path | str = DEFAULT_CONFIG) -> FastAPI:
    engine = Engine(config_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine.bus.bind_loop(asyncio.get_running_loop())
        engine.bus.subscribe("*", lambda ev: engine.broadcast(ev.to_json()))
        await engine.bus.publish("engine.started", version=__version__)
        log.info("engine ready in %.0f ms", (time.time() - engine.started_at) * 1000)
        yield
        await engine.bus.publish("engine.stopping")
        engine.store.close()

    app = FastAPI(title="CHATTERBOX engine", version=__version__, lifespan=lifespan)
    app.state.engine = engine

    # -- REST ----------------------------------------------------------
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__}

    @app.get("/api/status")
    async def status() -> dict[str, Any]:
        return engine.status()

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
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    await ws.send_text(json.dumps({"type": "error", "data": {"message": "invalid JSON"}}))
                    continue
                await handle_client_message(engine, ws, msg)
        except WebSocketDisconnect:
            pass
        finally:
            engine.clients.discard(ws)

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


async def handle_client_message(engine: Engine, ws: WebSocket, msg: dict[str, Any]) -> None:
    kind = msg.get("type")
    if kind == "ping":
        await ws.send_text(json.dumps({"type": "pong", "ts": time.time()}))
    elif kind == "say":
        text = str(msg.get("text", "")).strip()
        if text:
            # Typed speech: the Phase 1 stand-in for the microphone. Flows through the bus like real STT.
            await engine.bus.publish(
                Event(type="speech.final", data={"text": text, "language": "auto"}, source="typed")
            )
    elif kind == "status":
        await ws.send_text(json.dumps({"type": "status", "data": engine.status(), "ts": time.time()}))
    else:
        await ws.send_text(
            json.dumps({"type": "error", "data": {"message": f"unknown message type {kind!r}"}})
        )
