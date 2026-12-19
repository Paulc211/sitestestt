"""Key moments: when an ordinary trigger becomes a beat worth more voices and a later callback.

Detection is from triggers the engine already has (speech classification now, scene events from
the scenario now and from vision later). Nothing here guesses at the screen.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from engine.director.room import RoomState


@dataclass(frozen=True)
class KeyMoment:
    kind: str  # death | win | crash_streak | comeback | wanted
    title: str
    score: float  # 0..1 reaction-worthiness


class KeyMomentDetector:
    COOLDOWN_S = 60.0

    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock
        self.last: dict[str, float] = {}
        self.last_death_ts: float | None = None

    def observe(self, trigger: str, room: RoomState, data: dict | None = None) -> KeyMoment | None:
        now = self.clock()
        data = data or {}
        km: KeyMoment | None = None
        if trigger == "death":
            self.last_death_ts = now
            km = KeyMoment("death", "wasted", 0.8)
        elif trigger == "win":
            if self.last_death_ts is not None and now - self.last_death_ts <= 90:
                km = KeyMoment("comeback", "comeback: a win right after a death", 0.95)
            else:
                km = KeyMoment("win", "mission passed", 0.8)
        elif trigger == "crash":
            n = room.crash_streak()
            if n >= 3:
                km = KeyMoment("crash_streak", f"crash streak x{n}", 0.9)
        elif trigger == "cop":
            level = int(data.get("level") or room.wanted_level or 0)
            if level >= 3:
                km = KeyMoment("wanted", f"wanted level {level}", 0.7)
        if km is None:
            return None
        if now - self.last.get(km.kind, -1e9) < self.COOLDOWN_S:
            return None
        self.last[km.kind] = now
        return km
