"""FastAPI application: REST for settings/status/budget, WebSocket for live events, static UI + overlay."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from engine import __version__
from engine.budget.gate import BudgetGate
from engine.budget.ledger import Ledger
from engine.bus import Event, EventBus
from engine.chat.service import ChatService
from engine.coach.service import Coach
from engine.director.clock import StreamClock
from engine.inputs.scenario_player import ScenarioError, ScenarioPlayer, list_scenarios
from engine.integrations.obs import make_obs
from engine.memory.consolidate import Consolidator
from engine.memory.recall import Recall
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
        self,
        config_path: Path | str = DEFAULT_CONFIG,
        pricing_path: Path | str = DEFAULT_PRICING,
        port: int | None = None,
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
        self.recall = Recall(
            self.store, self.cast, self.clock.now, lambda: self.config_mgr.config.memory, self.sessions.night
        )
        self.consolidator = Consolidator(
            self.store,
            self.cast,
            lambda: self.config_mgr.config.memory,
            gateway=self.gateway,
            gate=self.gate,
            nickname=lambda: self.config_mgr.config.profile.nickname,
        )
        self.coach = Coach(
            self.store,
            self.cast,
            lambda: self.config_mgr.config.coach,
            gateway=self.gateway,
            gate=self.gate,
            defaults=lambda: self.config_mgr.config.model_dump(mode="json"),
        )
        self.chat = ChatService(
            self.bus,
            self.gateway,
            self.gate,
            self.sessions,
            self.cast,
            self.store,
            clock=self.clock,
            recall=self.recall,
        )
        self.chat.apply_config(cfg)
        self.player = ScenarioPlayer(self.bus, self.clock)
        self.obs = make_obs(cfg.obs.mode)
        self.chat.on_key_moment = self._on_key_moment
        self._scenario_paused_by_session = False
        self.token = new_token()
        write_token_file(self.data_dir / "engine.token", self.token)
        # `port` is the command-line override (--port): the Host check must match the port actually bound,
        # or every request is refused as a foreign host.
        self.port = port or cfg.app.port
        self.policy = SecurityPolicy(
            cfg.app.host, self.port, cfg.app.dev_origins, cfg.app.require_token, self.token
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

    # -- sessions and clips --------------------------------------------
    def session_summary(self) -> dict[str, Any]:
        sid = self.sessions.current_id
        snap = self.gate.snapshot(sid)
        con = self.store.connect()
        # Counted from the store, not from in-memory counters, so a recovered session reports correctly.
        row = con.execute(
            "SELECT COUNT(*) AS n, SUM(CASE WHEN source LIKE 'llm:%' THEN 1 ELSE 0 END) AS model "
            "FROM chat_messages WHERE session_id=?",
            (sid,),
        ).fetchone()
        moments = con.execute("SELECT COUNT(*) AS n FROM moments WHERE session_id=?", (sid,)).fetchone()["n"]
        msgs, model = int(row["n"] or 0), int(row["model"] or 0)
        return {
            "duration_s": round(self.sessions.elapsed_s(), 1),
            "messages": msgs,
            "moments": moments,
            "api_spend_usd": round(snap.spent_session_usd, 6),
            "provider_replies": model,
            "local_replies": msgs - model,
        }

    async def start_session(self, game: str | None = None, title: str | None = None) -> dict[str, Any]:
        if self.sessions.current_id:
            await self.end_session("replaced")
        cfg = self.config_mgr.config
        self.sessions.start(cfg.model_dump(mode="json"), game=game or cfg.profile.game, title=title)
        self.chat.provider_replies = self.chat.local_replies = 0
        return self.sessions.info()

    async def pause_session(self, reason: str = "user") -> dict[str, Any]:
        if self.sessions.pause(reason) and self.player.state == "playing":
            await self.player.pause()
            self._scenario_paused_by_session = True
        return self.sessions.info()

    async def resume_session(self) -> dict[str, Any]:
        if self.sessions.resume() and self._scenario_paused_by_session and self.player.state == "paused":
            await self.player.resume()
        self._scenario_paused_by_session = False
        return self.sessions.info()

    async def end_session(self, reason: str = "user") -> dict[str, Any]:
        if not self.sessions.current_id:
            return self.sessions.info()
        await self.player.stop()
        await self.chat.drain()
        summary = self.session_summary()
        sid = self.sessions.end(reason, summary)
        memory = None
        if sid and self.config_mgr.config.memory.consolidate_on_end:
            memory = await self.consolidate(sid)
        review = None
        coach_cfg = self.config_mgr.config.coach
        if sid and coach_cfg.enabled and coach_cfg.review_on_end:
            # After memory, so "what they will remember" is in the review.
            review = await self.review(sid)
        return {"id": sid, "state": "ended", "summary": summary, "memory": memory, "review": review}

    async def review(self, sid: str, rebuild: bool = True) -> dict[str, Any] | None:
        """Build the post-session review (engine/coach). Returns its scorecard; the document is stored."""
        try:
            r = await self.coach.get(sid, rebuild=rebuild)
        except Exception:
            log.exception("review failed for %s", sid)
            await self.bus.publish(Event(type="review.failed", data={"session": sid}, source="coach"))
            return None
        card = {"session": sid, **r["scorecard"], "model_pass": r.get("model_pass")}
        await self.bus.publish(Event(type="review.ready", data=card, source="coach"))
        return card

    async def consolidate(self, sid: str) -> dict[str, Any]:
        """The memory pass for one ended session (idempotent). See engine/memory/consolidate.py."""
        try:
            digest = await self.consolidator.run(sid)
        except Exception:
            log.exception("memory consolidation failed for %s", sid)
            await self.bus.publish(Event(type="memory.failed", data={"session": sid}, source="memory"))
            raise
        counts = digest.counts()
        await self.bus.publish(
            Event(type="memory.consolidated", data={"session": sid, **counts}, source="memory")
        )
        return counts

    async def mark_clip(self, title: str | None = None, by: str = "user") -> dict[str, Any]:
        """A clip-worthy moment: a `moments` row plus a replay-save request to the OBS client.

        With the Phase 1 mock the request is logged and nothing is saved; the result says so.
        """
        sid = self.sessions.current_id
        if not sid:
            raise HTTPException(409, "no session")
        title = (title or "").strip()[:120] or f"clip at {time.strftime('%H:%M:%S')}"
        cur = self.store.connect().execute(
            "INSERT INTO moments (session_id, ts, title, reaction_score, marked_by, kind, place, car) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                sid,
                self.clock.now(),
                title,
                round(self.chat.room.heat, 3),
                by,
                "clip",
                self.chat.room.place,
                self.chat.room.car,
            ),
        )
        mid = int(cur.lastrowid) if cur.lastrowid else None
        result = await self.obs.save_replay_buffer(title, mid)
        if result.get("saved"):
            self.store.connect().execute("UPDATE moments SET replay_saved=1 WHERE id=?", (mid,))
        await self.bus.publish(
            Event(
                type="clip.marked",
                data={"moment_id": mid, "title": title, "by": by, "obs": result},
                source="engine",
            )
        )
        return {"moment_id": mid, "title": title, "by": by, "obs": result}

    async def _on_key_moment(self, km: Any, moment_id: int | None) -> None:
        cfg = self.config_mgr.config.obs
        if cfg.auto_clip_key_moments and km.score >= cfg.auto_clip_min_score:
            result = await self.obs.save_replay_buffer(f"key moment: {km.title}", moment_id)
            await self.bus.publish(
                Event(
                    type="clip.marked",
                    data={"moment_id": moment_id, "title": km.title, "by": "director", "obs": result},
                    source="engine",
                )
            )

    def moments(self, session_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        sid = session_id or self.sessions.current_id
        if not sid:
            return []
        rows = (
            self.store.connect()
            .execute(
                "SELECT id, ts, title, reaction_score, marked_by, replay_saved FROM moments WHERE session_id=? ORDER BY id DESC LIMIT ?",
                (sid, limit),
            )
            .fetchall()
        )
        return [dict(r) for r in reversed(rows)]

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
            "obs": self.obs.status(),
            "overlay": {"url": f"http://{cfg.app.host}:{cfg.app.port}/overlay", **cfg.overlay.model_dump()},
            "memory": self.recall.summary(),
        }

    def cast_payload(self) -> list[dict[str, Any]]:
        stats = self.chat.persona_stats()
        history = {(r["a"], r["b"]): r for r in self.recall.relationships()}
        out = []
        for p in self.cast:
            d = p.public()
            d["session"] = stats.get(p.id, {"last_spoke_at": None, "messages": 0})
            d["nights"] = self.recall.persona_nights(p.id)
            d["history"] = {
                b: {k: r[k] for k in ("strength", "interactions", "shared_nights")}
                for (a, b), r in history.items()
                if a == p.id
            }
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
    config_path: Path | str = DEFAULT_CONFIG,
    pricing_path: Path | str = DEFAULT_PRICING,
    port: int | None = None,
) -> FastAPI:
    engine = Engine(config_path, pricing_path, port=port)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if engine.config_mgr.config.app.network_guard:
            netguard.install()
        engine.bus.bind_loop(asyncio.get_running_loop())
        engine.bus.subscribe("*", lambda ev: engine.broadcast(ev.to_json()))
        engine.recovered = engine.gate.recover()
        # A session left open by the previous run comes back paused; otherwise start one only if asked.
        if engine.sessions.recover() is None and engine.config_mgr.config.session.auto_start:
            cfg0 = engine.config_mgr.config
            engine.sessions.start(cfg0.model_dump(mode="json"), game=cfg0.profile.game)
        ticker = asyncio.create_task(engine.chat.run_ticks())
        await engine.bus.publish("engine.started", version=__version__, session=engine.sessions.current_id)
        log.info("engine ready in %.0f ms", (time.time() - engine.started_at) * 1000)
        yield
        ticker.cancel()
        await engine.player.stop()
        await engine.bus.publish("engine.stopping")
        await engine.chat.drain()
        engine.sessions.pause("engine stopped")  # not ended: the next run offers to resume it
        await engine.obs.close()
        engine.store.close()

    app = FastAPI(title="CHATTERBOX engine", version=__version__, lifespan=lifespan)
    app.state.engine = engine
    app.add_middleware(SecurityMiddleware, policy=engine.policy)

    # -- REST ----------------------------------------------------------
    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        # Platform fields are for the Windows validation report (tools/windows/validate.ps1).
        return {
            "ok": True,
            "version": __version__,
            "platform": platform.platform(),
            "python": platform.python_version(),
            "pid": os.getpid(),
            "data_dir": str(engine.data_dir),
            "ui": UI_DIST.exists(),
            "uptime_s": round(time.time() - engine.started_at, 1),
        }

    @app.post("/api/say")
    async def say(body: dict[str, Any]) -> dict[str, Any]:
        """Speech from a local bridge (token). The Windows mic bridge posts what Windows Speech heard here;
        it flows through the bus exactly like typed speech and like real STT will."""
        text = str(body.get("text", "")).strip()[:2000]
        if not text:
            raise HTTPException(422, "text is required")
        source = str(body.get("source") or "bridge")[:24]
        language = str(body.get("language") or "auto")[:8]
        await engine.bus.publish(
            Event(type="speech.final", data={"text": text, "language": language}, source=source)
        )
        return {"ok": True, "live": engine.sessions.live, "session": engine.sessions.current_id}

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

    @app.get("/api/session")
    async def session_get() -> dict[str, Any]:
        info = engine.sessions.info()
        info["summary"] = engine.session_summary() if engine.sessions.current_id else None
        return info

    @app.post("/api/session/start")
    async def session_start(body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        return await engine.start_session(body.get("game"), body.get("title"))

    @app.post("/api/session/pause")
    async def session_pause() -> dict[str, Any]:
        return await engine.pause_session()

    @app.post("/api/session/resume")
    async def session_resume() -> dict[str, Any]:
        return await engine.resume_session()

    @app.post("/api/session/end")
    async def session_end() -> dict[str, Any]:
        return await engine.end_session()

    @app.get("/api/sessions")
    async def sessions_list(n: int = 50) -> list[dict[str, Any]]:
        return engine.sessions.history(min(max(n, 1), 500))

    @app.get("/api/sessions/{sid}")
    async def session_detail(sid: str, n: int = 500) -> dict[str, Any]:
        rows = [s for s in engine.sessions.history(500) if s["id"] == sid]
        if not rows:
            raise HTTPException(404, "no such session")
        return {
            **rows[0],
            "chat": engine.chat.recent(min(max(n, 1), 2000), session_id=sid),
            "moments": engine.moments(sid),
        }

    @app.get("/api/moments")
    async def moments_list(n: int = 100) -> list[dict[str, Any]]:
        return engine.moments(limit=min(max(n, 1), 500))

    @app.post("/api/clip")
    async def clip(body: dict[str, Any] | None = None) -> dict[str, Any]:
        return await engine.mark_clip((body or {}).get("title"))

    @app.post("/api/session/new")
    async def new_session(body: dict[str, Any] | None = None) -> dict[str, Any]:
        """M2 name, kept: ends the current session (if any) and starts a new one."""
        return await engine.start_session((body or {}).get("game"))

    # -- memory (M6) -------------------------------------------------------
    @app.get("/api/memory")
    async def memory_list(
        kind: str | None = None,
        persona: str | None = None,
        q: str | None = None,
        forgotten: bool = False,
        n: int = 200,
    ) -> list[dict[str, Any]]:
        return [m.public() for m in engine.recall.list(kind, persona, q, forgotten, min(max(n, 1), 1000))]

    @app.get("/api/memory/summary")
    async def memory_summary() -> dict[str, Any]:
        return engine.recall.summary()

    @app.get("/api/memory/relationships")
    async def memory_relationships() -> list[dict[str, Any]]:
        return engine.recall.relationships()

    @app.put("/api/memory/{mid}")
    async def memory_edit(mid: int, body: dict[str, Any]) -> dict[str, Any]:
        if engine.recall.get(mid) is None:
            raise HTTPException(404, "no such memory")
        text = body.get("text")
        if text is not None and not str(text).strip():
            raise HTTPException(422, "text must not be empty")
        strength = body.get("strength")
        try:
            m = engine.recall.edit(
                mid,
                str(text) if text is not None else None,
                float(strength) if strength is not None else None,
            )
        except (TypeError, ValueError) as e:
            raise HTTPException(422, "strength must be a number") from e
        await engine.bus.publish(
            Event(type="memory.changed", data={"memory_id": mid, "action": "edit"}, source="memory")
        )
        return m.public() if m else {}

    @app.delete("/api/memory/{mid}")
    async def memory_forget(mid: int, hard: bool = False) -> dict[str, Any]:
        """Forget everywhere: Recall stops returning it and any planned line with it is skipped."""
        if not engine.recall.forget(mid, hard):
            raise HTTPException(404, "no such memory")
        await engine.bus.publish(
            Event(
                type="memory.changed",
                data={"memory_id": mid, "action": "delete" if hard else "forget"},
                source="memory",
            )
        )
        return {"ok": True, "memory_id": mid, "hard": hard}

    @app.post("/api/memory/{mid}/restore")
    async def memory_restore(mid: int) -> dict[str, Any]:
        if not engine.recall.restore(mid):
            raise HTTPException(404, "no such memory")
        await engine.bus.publish(
            Event(type="memory.changed", data={"memory_id": mid, "action": "restore"}, source="memory")
        )
        return {"ok": True, "memory_id": mid}

    @app.post("/api/memory/forget")
    async def memory_forget_many(body: dict[str, Any] | None = None) -> dict[str, Any]:
        """{"session": id} forgets one night's memories; {"all": true} forgets everything (hard: true deletes)."""
        body = body or {}
        hard = bool(body.get("hard", False))
        if body.get("all"):
            n = engine.recall.forget_all(hard)
        elif body.get("session"):
            n = engine.recall.forget_session(str(body["session"]), hard)
        else:
            raise HTTPException(422, "send {session: id} or {all: true}")
        await engine.bus.publish(
            Event(type="memory.changed", data={"action": "forget_many", "count": n}, source="memory")
        )
        return {"ok": True, "count": n, "hard": hard}

    @app.post("/api/memory/consolidate/{sid}")
    async def memory_consolidate(sid: str, force: bool = False) -> dict[str, Any]:
        """Run (or re-run) the memory pass for an ended session. Idempotent; `force` re-runs a done one."""
        row = engine.store.connect().execute("SELECT state FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            raise HTTPException(404, "no such session")
        if sid == engine.sessions.current_id:
            raise HTTPException(409, "end the session first")
        if engine.consolidator.consolidated(sid) and not force:
            raise HTTPException(409, "already consolidated; use ?force=true to run again")
        return await engine.consolidate(sid)

    # -- review (M7) ---------------------------------------------------------
    def _review_response(r: dict[str, Any], fmt: str) -> Any:
        if fmt == "md":
            return PlainTextResponse(engine.coach.markdown(r), media_type="text/markdown; charset=utf-8")
        return r

    @app.get("/api/review")
    async def review_latest(format: str = "json") -> Any:
        """The review of the last ended session, or of the live one so far."""
        sid = engine.sessions.current_id or engine.coach.latest_session()
        if not sid:
            raise HTTPException(404, "no session to review yet")
        return _review_response(await engine.coach.get(sid), format)

    @app.get("/api/review/trend")
    async def review_trend() -> dict[str, Any]:
        sid = engine.coach.latest_session()
        if not sid:
            return {"now": {}, "previous": [], "delta": {}}
        r = await engine.coach.get(sid)
        return {"session_id": sid, **r["trend"]}

    @app.get("/api/review/{sid}")
    async def review_get(sid: str, format: str = "json") -> Any:
        """Stored review of a session (built on first read; a live session gets a 'so far' review, not stored)."""
        try:
            r = await engine.coach.get(sid)
        except KeyError:
            raise HTTPException(404, "no such session") from None
        return _review_response(r, format)

    @app.post("/api/review/{sid}/rebuild")
    async def review_rebuild(sid: str) -> dict[str, Any]:
        """Rebuild the review from the stored log (token). Runs the coaching model pass again."""
        try:
            return await engine.coach.get(sid, rebuild=True)
        except KeyError:
            raise HTTPException(404, "no such session") from None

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
        # Playing a scenario means going live: start a session if there is none, resume a paused one.
        if not engine.sessions.current_id:
            await engine.start_session()
        elif engine.sessions.state == "paused":
            await engine.resume_session()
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

        @app.get("/overlay")
        async def overlay():
            """OBS Browser Source page: transparent, read-only, no token needed."""
            return FileResponse(UI_DIST / "overlay.html")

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
