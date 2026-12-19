"""RoomState: what the Director knows about the room right now.

A rolling window of who said what and when, a decaying "heat" that big moments raise, the
streamer's last words and car and place, and a per-persona session record (what they said, to
whom, their last message id). Future spontaneous viewer-to-viewer conversation reads from the
same record: it is the conversational memory of the session, independent of the database.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

HEAT_HALF_LIFE_S = 90.0
WINDOW_S = 300.0  # how much of the room's recent past is kept in memory


@dataclass
class RoomMessage:
    id: int | None
    ts: float
    persona_id: str
    text: str
    trigger: str
    beat_id: str
    reply_to: int | None = None  # message id this answers
    addressed_to: str | None = None  # persona id or "streamer"


@dataclass
class PersonaSession:
    """One persona's session so far: enough for a later turn to be consistent with what it said."""

    last_spoke_at: float = 0.0
    messages: int = 0
    last_message_id: int | None = None
    recent: deque[RoomMessage] = field(default_factory=lambda: deque(maxlen=12))
    addressed_by: dict[str, int] = field(default_factory=dict)  # who talks to them, how often


@dataclass
class RoomState:
    clock: Callable[[], float]
    messages: deque[RoomMessage] = field(default_factory=deque)
    personas: dict[str, PersonaSession] = field(default_factory=dict)
    _heat: float = 0.0
    _heat_ts: float = 0.0
    streamer_last_speech_ts: float = 0.0
    last_said: str | None = None
    car: str | None = None
    place: str | None = None
    crashes: int = 0
    crash_ts: deque[float] = field(default_factory=lambda: deque(maxlen=10))
    wanted_level: int = 0
    scene: str | None = None  # last scene kind from vision or the scenario: driving | menu | idle | ...
    zero_message_stimuli: int = 0
    stimuli: int = 0

    def reset(self) -> None:
        now = self.clock()
        self.messages.clear()
        self.personas.clear()
        self._heat, self._heat_ts = 0.0, now
        self.streamer_last_speech_ts = now
        self.last_said = self.car = self.place = self.scene = None
        self.crashes, self.wanted_level = 0, 0
        self.crash_ts.clear()
        self.zero_message_stimuli = self.stimuli = 0

    # -- writes -------------------------------------------------------------
    def record(self, m: RoomMessage) -> None:
        self.messages.append(m)
        ps = self.personas.setdefault(m.persona_id, PersonaSession())
        ps.last_spoke_at, ps.messages, ps.last_message_id = m.ts, ps.messages + 1, m.id
        ps.recent.append(m)
        if m.addressed_to:
            tgt = self.personas.setdefault(m.addressed_to, PersonaSession())
            tgt.addressed_by[m.persona_id] = tgt.addressed_by.get(m.persona_id, 0) + 1
        self._trim()

    def bump_heat(self, amount: float) -> None:
        self._heat = min(1.0, self.heat + amount)
        self._heat_ts = self.clock()

    def _trim(self) -> None:
        cutoff = self.clock() - WINDOW_S
        while self.messages and self.messages[0].ts < cutoff:
            self.messages.popleft()

    # -- reads --------------------------------------------------------------
    @property
    def heat(self) -> float:
        dt = max(0.0, self.clock() - self._heat_ts)
        return self._heat * math.pow(0.5, dt / HEAT_HALF_LIFE_S)

    def msgs_last(self, seconds: float) -> int:
        cutoff = self.clock() - seconds
        return sum(1 for m in self.messages if m.ts >= cutoff)

    def msgs_per_min(self) -> float:
        return float(self.msgs_last(60))

    def last_spoke(self, persona_id: str) -> float:
        return self.personas.get(persona_id, PersonaSession()).last_spoke_at

    def quiet_for(self) -> float:
        return self.clock() - self.streamer_last_speech_ts

    def crash_streak(self, within_s: float = 120.0) -> int:
        cutoff = self.clock() - within_s
        return sum(1 for t in self.crash_ts if t >= cutoff)

    def snapshot(self) -> dict[str, Any]:
        return {
            "heat": round(self.heat, 3),
            "msgs_per_min": self.msgs_per_min(),
            "msgs_last_5min": self.msgs_last(300),
            "quiet_for_s": round(self.quiet_for(), 1),
            "crashes": self.crashes,
            "crash_streak": self.crash_streak(),
            "wanted_level": self.wanted_level,
            "car": self.car,
            "place": self.place,
            "scene": self.scene,
            "last_said": self.last_said,
            "stimuli": self.stimuli,
            "zero_message_stimuli": self.zero_message_stimuli,
            "personas": {
                pid: {
                    "last_spoke_at": ps.last_spoke_at or None,
                    "messages": ps.messages,
                    "last_message_id": ps.last_message_id,
                    "addressed_by": ps.addressed_by,
                }
                for pid, ps in self.personas.items()
            },
        }
