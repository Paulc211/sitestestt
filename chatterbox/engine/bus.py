"""Typed, in-process event bus.

Everything that happens in CHATTERBOX (speech, scene changes, chat messages,
budget changes, user actions) is published here. Modules subscribe by event
type, or to "*" for everything. Handlers may be sync or async. A failing
handler is logged and isolated; it never breaks publishing to others.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

Handler = Callable[["Event"], Awaitable[None] | None]


@dataclass(frozen=True)
class Event:
    type: str  # dotted, e.g. "speech.final", "chat.message", "budget.warning"
    data: dict[str, Any] = field(default_factory=dict)
    ts: float = field(default_factory=time.time)
    source: str = "engine"

    def to_json(self) -> dict[str, Any]:
        return {"type": self.type, "data": self.data, "ts": self.ts, "source": self.source}


class EventBus:
    def __init__(self, history: int = 500) -> None:
        self._subs: dict[str, list[Handler]] = {}
        self._history: deque[Event] = deque(maxlen=history)
        self._loop: asyncio.AbstractEventLoop | None = None

    # -- subscription -------------------------------------------------
    def subscribe(self, event_type: str, handler: Handler) -> Callable[[], None]:
        """Subscribe to an exact type, a prefix ("speech.*") or everything ("*"). Returns an unsubscribe."""
        self._subs.setdefault(event_type, []).append(handler)

        def unsubscribe() -> None:
            lst = self._subs.get(event_type, [])
            if handler in lst:
                lst.remove(handler)

        return unsubscribe

    def _matching(self, event_type: str) -> list[Handler]:
        out: list[Handler] = []
        for pattern, handlers in self._subs.items():
            if (
                pattern == "*"
                or pattern == event_type
                or (pattern.endswith(".*") and event_type.startswith(pattern[:-1]))
            ):
                out.extend(handlers)
        return out

    # -- publishing ---------------------------------------------------
    async def publish(self, event: Event | str, **data: Any) -> Event:
        ev = event if isinstance(event, Event) else Event(type=event, data=data)
        self._history.append(ev)
        for handler in self._matching(ev.type):
            try:
                result = handler(ev)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                log.exception("handler %s failed on %s", getattr(handler, "__name__", handler), ev.type)
        return ev

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish_threadsafe(self, event: Event | str, **data: Any) -> None:
        """Publish from a non-async thread (audio callbacks, OBS callbacks)."""
        if self._loop is None:
            raise RuntimeError("EventBus.bind_loop() must be called before publish_threadsafe()")
        ev = event if isinstance(event, Event) else Event(type=event, data=data)
        asyncio.run_coroutine_threadsafe(self.publish(ev), self._loop)

    # -- introspection ------------------------------------------------
    def history(self, n: int | None = None, prefix: str | None = None) -> list[Event]:
        items = [e for e in self._history if prefix is None or e.type.startswith(prefix)]
        return items[-n:] if n else items

    def subscriber_count(self) -> int:
        return sum(len(v) for v in self._subs.values())
