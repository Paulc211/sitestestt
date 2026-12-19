"""StreamClock: the clock everything conversational runs on.

At 1x it is wall time. When a scenario plays at 20x the clock runs 20x faster, so cooldowns,
pacing windows, silence timers and reply delays all stay consistent in *stream* seconds. Tests
can freeze it and step it by hand. Money (the ledger) stays on real time and never uses this.
"""

from __future__ import annotations

import asyncio
import time


class StreamClock:
    def __init__(self, speed: float = 1.0) -> None:
        self._real0 = time.time()
        self._stream0 = self._real0
        self._speed = max(0.01, speed)
        self._frozen: float | None = None

    @property
    def speed(self) -> float:
        return self._speed

    def now(self) -> float:
        if self._frozen is not None:
            return self._frozen
        return self._stream0 + (time.time() - self._real0) * self._speed

    def set_speed(self, speed: float) -> None:
        """Change speed without a jump: the stream time continues from where it is."""
        now = self.now()
        self._stream0, self._real0 = now, time.time()
        self._speed = max(0.01, min(100.0, speed))

    async def sleep(self, stream_seconds: float) -> None:
        if stream_seconds <= 0 or self._frozen is not None:
            await asyncio.sleep(0)
            return
        await asyncio.sleep(stream_seconds / self._speed)

    # -- tests -------------------------------------------------------------
    def freeze(self, at: float | None = None) -> None:
        self._frozen = self.now() if at is None else at

    def advance(self, seconds: float) -> None:
        if self._frozen is None:
            raise RuntimeError("advance() needs a frozen clock")
        self._frozen += seconds

    def thaw(self) -> None:
        if self._frozen is not None:
            self._stream0, self._real0, self._frozen = self._frozen, time.time(), None
