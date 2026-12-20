"""Frozen-clock simulation: replay scenario events instantly in stream time.

The StreamClock is frozen and stepped by hand; reply delays collapse, cooldowns, pacing windows and
silence timers all measure stream seconds. Deterministic and fast: a 13-minute session runs in
well under a second.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from engine.app import Engine
from engine.bus import Event
from engine.inputs.scenario_player import SCENARIOS_DIR, load_scenario


class Sim:
    def __init__(self, config_path: Path, seed: int = 7, **director: Any) -> None:
        self.engine = Engine(config_path)
        if director:
            self.engine.config_mgr.update({"director": director}, persist=False)
        self.engine.chat.rng.seed(seed)
        self.engine.chat.director.rng.seed(seed)
        self.engine.chat.banter.rng.seed(seed)
        self.clock = self.engine.clock
        self.messages: list[dict[str, Any]] = []
        self.notes: list[dict[str, Any]] = []
        self.engine.bus.subscribe(
            "chat.message", lambda ev: self.messages.append({**ev.data, "stream_ts": self.clock.now()})
        )
        self.engine.bus.subscribe("director.note", lambda ev: self.notes.append(ev.data))

    async def start(self, t0: float = 1_000_000.0) -> None:
        self.engine.bus.bind_loop(asyncio.get_running_loop())
        self.clock.freeze(t0)
        self.engine.sessions.start(self.engine.config_mgr.config.model_dump(mode="json"))  # as the app does
        await asyncio.sleep(0)  # let session.started reach the chat service before the first stimulus
        self.engine.chat.room.reset()

    async def step_to(self, t: float, tick_every: float = 2.0) -> None:
        """Advance stream time to t (relative to start), ticking the chat loop on the way."""
        target = self.t0 + t
        while self.clock.now() + tick_every <= target:
            self.clock.advance(tick_every)
            await self.engine.chat.tick()
            await self.engine.chat.drain()
        if self.clock.now() < target:
            self.clock.freeze(target)

    @property
    def t0(self) -> float:
        return 1_000_000.0

    async def emit(self, ev: dict[str, Any]) -> None:
        if ev["type"] == "speech":
            await self.engine.bus.publish(
                Event(
                    type="speech.final",
                    data={"text": ev["text"], "language": ev.get("lang", "auto")},
                    source="scenario",
                )
            )
        else:
            data = {k: v for k, v in ev.items() if k not in ("type", "t")}
            await self.engine.bus.publish(Event(type="scene.event", data=data, source="scenario"))
        await self.engine.chat.drain()

    async def play(self, scenario: str = "gta_session", until: float | None = None) -> None:
        sc = load_scenario(SCENARIOS_DIR / f"{scenario}.json")
        for ev in sc["events"]:
            if until is not None and ev["t"] > until:
                break
            await self.step_to(float(ev["t"]))
            await self.emit(ev)
        await self.step_to((until if until is not None else sc["duration_s"]) + 10)

    async def end(self) -> dict[str, Any]:
        """End the session the way the app does: summary, then memory consolidation."""
        return await self.engine.end_session()

    def close(self) -> None:
        if self.engine.sessions.current_id:
            self.engine.sessions.end()
        self.engine.store.close()

    # -- analysis ------------------------------------------------------------
    def max_per_minute(self) -> int:
        ts = sorted(m["stream_ts"] for m in self.messages)
        best, j = 0, 0
        for i, t in enumerate(ts):
            while ts[j] < t - 60:
                j += 1
            best = max(best, i - j + 1)
        return best

    def by_beat(self) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for m in self.messages:
            out.setdefault(m["beat_id"], []).append(m)
        return out
