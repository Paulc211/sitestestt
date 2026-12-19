"""ScenarioPlayer: replays a scripted session onto the bus, at 1x for feel or 20x for tests.

A scenario is JSON: timestamped speech (what the streamer says, EN/ES/Spanglish) and scene events
(crash, death, win, wanted level, location, menu, idle). Scene events are *scripted stand-ins* for
vision; they come from the file, never from guessing at the microphone. Phase 2's vision adapter
publishes the same `scene.event` shape, so the Director does not change.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

from engine.bus import Event, EventBus
from engine.director.clock import StreamClock

log = logging.getLogger(__name__)
SCENARIOS_DIR = Path(__file__).resolve().parents[2] / "scenarios"
MAX_SPEED = 50.0


class ScenarioError(ValueError):
    pass


def load_scenario(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("id", "title", "events"):
        if key not in data:
            raise ScenarioError(f"{path.name}: missing {key!r}")
    last = -1.0
    for i, ev in enumerate(data["events"]):
        if ev.get("type") not in ("speech", "scene"):
            raise ScenarioError(f"{path.name}: event {i} has type {ev.get('type')!r}, want speech or scene")
        t = float(ev.get("t", -1))
        if t < last:
            raise ScenarioError(f"{path.name}: event {i} is out of order (t={t} < {last})")
        last = t
        if ev["type"] == "speech" and not str(ev.get("text", "")).strip():
            raise ScenarioError(f"{path.name}: speech event {i} has no text")
        if ev["type"] == "scene" and not ev.get("kind"):
            raise ScenarioError(f"{path.name}: scene event {i} has no kind")
    data["duration_s"] = float(data.get("duration_s") or (last + 5))
    return data


def list_scenarios(folder: Path = SCENARIOS_DIR) -> list[dict[str, Any]]:
    out = []
    for p in sorted(folder.glob("*.json")):
        s = load_scenario(p)
        out.append(
            {
                "id": s["id"],
                "title": s["title"],
                "duration_s": s["duration_s"],
                "events": len(s["events"]),
                "speech": sum(1 for e in s["events"] if e["type"] == "speech"),
                "scene": sum(1 for e in s["events"] if e["type"] == "scene"),
            }
        )
    return out


class ScenarioPlayer:
    def __init__(self, bus: EventBus, clock: StreamClock, folder: Path = SCENARIOS_DIR) -> None:
        self.bus, self.clock, self.folder = bus, clock, folder
        self.scenario: dict[str, Any] | None = None
        self.state = "stopped"  # stopped | playing | paused | finished
        self.index = 0
        self.position_s = 0.0  # scenario seconds already played
        self._task: asyncio.Task | None = None
        self._resume = asyncio.Event()
        self._resume.set()
        self._segment_start: tuple[float, float] | None = None  # (real time, position) when playing began

    # -- control ------------------------------------------------------------
    def find(self, scenario_id: str) -> Path:
        for p in self.folder.glob("*.json"):
            if json.loads(p.read_text(encoding="utf-8")).get("id") == scenario_id:
                return p
        raise ScenarioError(f"no scenario {scenario_id!r}")

    async def play(self, scenario_id: str, speed: float = 1.0) -> dict[str, Any]:
        scenario = load_scenario(
            self.find(scenario_id)
        )  # validate first: a bad id does not stop a running one
        await self.stop()
        self.scenario = scenario
        self.index, self.position_s = 0, 0.0
        self.clock.set_speed(max(0.1, min(MAX_SPEED, speed)))
        self.state = "playing"
        self._resume.set()
        self._task = asyncio.create_task(self._run())
        await self._announce()
        return self.info()

    async def pause(self) -> dict[str, Any]:
        if self.state == "playing":
            self.position_s = self.position()
            self._segment_start = None
            self.state = "paused"
            self._resume.clear()
            await self._announce()
        return self.info()

    async def resume(self) -> dict[str, Any]:
        if self.state == "paused":
            self.state = "playing"
            self._resume.set()
            await self._announce()
        return self.info()

    async def set_speed(self, speed: float) -> dict[str, Any]:
        self.position_s = self.position()
        self._segment_start = None
        self.clock.set_speed(max(0.1, min(MAX_SPEED, speed)))
        if self.state == "playing":
            self._segment_start = (time.time(), self.position_s)
        await self._announce()
        return self.info()

    async def stop(self) -> dict[str, Any]:
        task, self._task = self._task, None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass  # the expected way a playing task ends
            except Exception:  # noqa: BLE001 - a crashed run was already logged by _run
                log.debug("scenario task ended with an error")
        changed = self.state != "stopped"
        self.state = "stopped"
        self._segment_start = None
        self.position_s = 0.0
        self.clock.set_speed(1.0)
        if changed:
            await self._announce()
        return self.info()

    async def wait(self) -> None:
        """Block until the current scenario finishes (tests, the headless tool)."""
        if self._task:
            await self._task

    # -- read side ----------------------------------------------------------
    def position(self) -> float:
        if self.state == "playing" and self._segment_start:
            real0, pos0 = self._segment_start
            return pos0 + (time.time() - real0) * self.clock.speed
        return self.position_s

    def info(self) -> dict[str, Any]:
        s = self.scenario
        return {
            "state": self.state,
            "id": s["id"] if s else None,
            "title": s["title"] if s else None,
            "speed": self.clock.speed,
            "position_s": round(self.position(), 1),
            "duration_s": s["duration_s"] if s else None,
            "next_index": self.index,
            "events": len(s["events"]) if s else 0,
        }

    async def _announce(self) -> None:
        await self.bus.publish(Event(type="scenario.state", data=self.info(), source="scenario"))

    # -- the loop -----------------------------------------------------------
    async def _run(self) -> None:
        assert self.scenario is not None
        events = self.scenario["events"]
        try:
            while self.index < len(events):
                await self._resume.wait()
                if self._segment_start is None:
                    self._segment_start = (time.time(), self.position_s)
                ev = events[self.index]
                if not await self._wait_until(float(ev["t"])):
                    continue  # paused: go back to waiting for resume
                self.index += 1
                await self._emit(ev)
            self.position_s = self.scenario["duration_s"]
            self.state = "finished"
            self._segment_start = None
            self.clock.set_speed(1.0)
            await self._announce()
            await self.bus.publish(
                Event(type="scenario.finished", data={"id": self.scenario["id"]}, source="scenario")
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("scenario player failed")
            self.state = "stopped"
            await self._announce()

    async def _wait_until(self, t: float) -> bool:
        """Sleep in short real-time slices until scenario time t. False if paused meanwhile.

        Slicing means a pause or a speed change takes effect within a quarter second, not at the
        next event.
        """
        while True:
            remaining = t - self.position()
            if remaining <= 0:
                return True
            await asyncio.sleep(min(remaining / self.clock.speed, 0.25))
            if not self._resume.is_set():
                return False

    async def _emit(self, ev: dict[str, Any]) -> None:
        if ev["type"] == "speech":
            await self.bus.publish(
                Event(
                    type="speech.final",
                    data={"text": ev["text"], "language": ev.get("lang", "auto"), "scenario_t": ev["t"]},
                    source="scenario",
                )
            )
        else:
            data = {k: v for k, v in ev.items() if k not in ("type", "t")}
            data["scenario_t"] = ev["t"]
            await self.bus.publish(Event(type="scene.event", data=data, source="scenario"))
