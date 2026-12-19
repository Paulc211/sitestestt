"""Stream sessions. M2 keeps this minimal: one current session, rows in the `sessions` table.
The per-session budget is scoped to the current session id. M6 adds titles, notes, review."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from engine.bus import EventBus
from engine.memory.store import MemoryStore


class SessionManager:
    def __init__(self, store: MemoryStore, bus: EventBus | None = None) -> None:
        self.store = store
        self.bus = bus
        self.current_id: str | None = None
        self.started_at: float | None = None

    def start(self, config_snapshot: dict[str, Any] | None = None, game: str | None = None) -> str:
        if self.current_id:
            self.end()
        sid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        self.store.connect().execute(
            "INSERT INTO sessions (id, started_at, game, config_snapshot) VALUES (?,?,?,?)",
            (sid, time.time(), game, json.dumps(config_snapshot or {})),
        )
        self.current_id, self.started_at = sid, time.time()
        if self.bus is not None and self.bus._loop is not None:
            self.bus.publish_threadsafe("session.started", id=sid)
        return sid

    def end(self) -> None:
        if not self.current_id:
            return
        self.store.connect().execute(
            "UPDATE sessions SET ended_at=? WHERE id=?", (time.time(), self.current_id)
        )
        if self.bus is not None and self.bus._loop is not None:
            self.bus.publish_threadsafe("session.ended", id=self.current_id)
        self.current_id, self.started_at = None, None

    def info(self) -> dict[str, Any]:
        return {"id": self.current_id, "started_at": self.started_at}
