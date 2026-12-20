"""Stream sessions: live, paused, ended. One current session; everything persisted in `sessions`.

A session is what the overlay shows, what the per-session budget is scoped to, and what the chat
log, moments and (later) memory consolidation hang off. The engine does not end a session on
shutdown: it pauses it, so a crash or a restart lets the streamer resume the same session (same
id, same spend, same log) or end it from the UI.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from engine.bus import EventBus
from engine.memory.store import MemoryStore

STATES = ("live", "paused", "ended")


class SessionManager:
    def __init__(self, store: MemoryStore, bus: EventBus | None = None) -> None:
        self.store = store
        self.bus = bus
        self.current_id: str | None = None
        self.started_at: float | None = None
        self.state: str = "ended"  # no session
        self.paused_at: float | None = None
        self.paused_s: float = 0.0
        self.recovered = False

    # -- lifecycle ------------------------------------------------------------
    def start(
        self, config_snapshot: dict[str, Any] | None = None, game: str | None = None, title: str | None = None
    ) -> str:
        if self.current_id:
            self.end("replaced")
        sid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
        now = time.time()
        con = self.store.connect()
        night = int(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]) + 1
        con.execute(
            "INSERT INTO sessions (id, started_at, game, config_snapshot, state, title, paused_s, night) "
            "VALUES (?,?,?,?,?,?,0,?)",
            (
                sid,
                now,
                game,
                json.dumps(config_snapshot or {}),
                "live",
                title or time.strftime("%a %b %d, %H:%M"),
                night,
            ),
        )
        self.current_id, self.started_at, self.state = sid, now, "live"
        self.paused_at, self.paused_s, self.recovered = None, 0.0, False
        self._emit("session.started", id=sid)
        return sid

    def pause(self, reason: str = "user") -> bool:
        if not self.current_id or self.state != "live":
            return False
        self.paused_at = time.time()
        self.state = "paused"
        self.store.connect().execute(
            "UPDATE sessions SET state='paused', paused_at=? WHERE id=?", (self.paused_at, self.current_id)
        )
        self._emit("session.paused", id=self.current_id, reason=reason)
        return True

    def resume(self) -> bool:
        if not self.current_id or self.state != "paused":
            return False
        if self.paused_at is not None:
            self.paused_s += time.time() - self.paused_at
        self.paused_at, self.state = None, "live"
        self.store.connect().execute(
            "UPDATE sessions SET state='live', paused_at=NULL, paused_s=? WHERE id=?",
            (self.paused_s, self.current_id),
        )
        self._emit("session.resumed", id=self.current_id)
        return True

    def end(self, reason: str = "user", summary: dict[str, Any] | None = None) -> str | None:
        if not self.current_id:
            return None
        sid = self.current_id
        if self.state == "paused" and self.paused_at is not None:
            self.paused_s += time.time() - self.paused_at
        self.store.connect().execute(
            "UPDATE sessions SET ended_at=?, state='ended', paused_at=NULL, paused_s=?, ended_reason=?, summary=? WHERE id=?",
            (time.time(), self.paused_s, reason, json.dumps(summary or {}), sid),
        )
        self._emit("session.ended", id=sid, reason=reason)
        self.current_id, self.started_at, self.state = None, None, "ended"
        self.paused_at, self.paused_s, self.recovered = None, 0.0, False
        return sid

    def recover(self) -> str | None:
        """At startup: reopen a session the previous run left open, paused, so nothing is lost."""
        row = (
            self.store.connect()
            .execute(
                "SELECT id, started_at, paused_s, paused_at FROM sessions WHERE ended_at IS NULL ORDER BY started_at DESC LIMIT 1"
            )
            .fetchone()
        )
        if row is None:
            return None
        now = time.time()
        self.current_id, self.started_at = row["id"], float(row["started_at"])
        self.paused_s = float(row["paused_s"] or 0.0)
        # Time between the previous run's last pause (or its crash) and now counts as paused.
        self.paused_at = float(row["paused_at"]) if row["paused_at"] else now
        self.state, self.recovered = "paused", True
        self.store.connect().execute(
            "UPDATE sessions SET state='paused', paused_at=? WHERE id=?", (self.paused_at, self.current_id)
        )
        # Older rows (M1-M4) that were never ended get the same treatment, once.
        self.store.connect().execute(
            "UPDATE sessions SET ended_at=started_at, state='ended', ended_reason='abandoned' WHERE ended_at IS NULL AND id<>?",
            (self.current_id,),
        )
        return self.current_id

    # -- read side -----------------------------------------------------------------
    @property
    def live(self) -> bool:
        return self.state == "live"

    def elapsed_s(self) -> float:
        """Live time: wall time since start minus time spent paused."""
        if not self.started_at:
            return 0.0
        paused = self.paused_s + ((time.time() - self.paused_at) if self.paused_at else 0.0)
        return max(0.0, time.time() - self.started_at - paused)

    def night(self, session_id: str | None = None) -> int | None:
        """Ordinal of a session: 1 = the first night ever. None without a session."""
        sid = session_id or self.current_id
        if not sid:
            return None
        row = self.store.connect().execute("SELECT night FROM sessions WHERE id=?", (sid,)).fetchone()
        return int(row["night"]) if row and row["night"] is not None else None

    def info(self) -> dict[str, Any]:
        title, night = None, None
        if self.current_id:
            row = (
                self.store.connect()
                .execute("SELECT title, night FROM sessions WHERE id=?", (self.current_id,))
                .fetchone()
            )
            title = row["title"] if row else None
            night = row["night"] if row else None
        return {
            "id": self.current_id,
            "state": self.state if self.current_id else "none",
            "title": title,
            "night": night,
            "started_at": self.started_at,
            "elapsed_s": round(self.elapsed_s(), 1),
            "paused_s": round(self.paused_s + ((time.time() - self.paused_at) if self.paused_at else 0.0), 1),
            "recovered": self.recovered,
        }

    def history(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = (
            self.store.connect()
            .execute(
                "SELECT s.id, s.title, s.game, s.started_at, s.ended_at, s.state, s.paused_s, s.ended_reason, s.summary, "
                "s.night, s.consolidated_at, "
                "(SELECT COUNT(*) FROM chat_messages c WHERE c.session_id=s.id) AS messages, "
                "(SELECT COUNT(*) FROM moments m WHERE m.session_id=s.id) AS moments "
                "FROM sessions s ORDER BY s.started_at DESC LIMIT ?",
                (limit,),
            )
            .fetchall()
        )
        out = []
        for r in rows:
            d = dict(r)
            d["summary"] = json.loads(d["summary"]) if d.get("summary") else {}
            end = d["ended_at"] or time.time()
            d["duration_s"] = round(max(0.0, end - d["started_at"] - (d["paused_s"] or 0.0)), 1)
            if d["id"] == self.current_id:
                d["state"] = self.state
                d["duration_s"] = round(self.elapsed_s(), 1)
            out.append(d)
        return out

    def _emit(self, kind: str, **data: Any) -> None:
        if self.bus is not None and self.bus._loop is not None:
            self.bus.publish_threadsafe(kind, **data)
