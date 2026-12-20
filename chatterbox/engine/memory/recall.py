"""Recall: what the audience may bring up right now, rationed so it feels like memory, not a database.

Reads `memories` and `relationships`, never writes memories (consolidation does). It decides which
memory fits a trigger, keeps every reference inside the per-night cap and the minimum gap, marks
what was used, and turns a memory into Context slots so a persona's own bank line can say it.
A forgotten memory is never returned; a step already planned with it is skipped when performed.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from engine.memory.store import MemoryStore
from engine.personas.banter import Context
from engine.personas.model import Cast, Persona
from engine.settings.config import MemorySection

# Which memory kinds fit which reaction, in order of preference.
KINDS_FOR_TRIGGER: dict[str, tuple[str, ...]] = {
    "crash": ("joke", "lore"),
    "death": ("lore", "joke"),
    "win": ("promise", "lore"),
    "cop": ("joke", "lore"),
    "fail": ("joke",),
    "question": ("joke",),
    "driving": ("lore",),
    "story": ("lore",),
    "speech": ("joke", "promise"),
    "silence": ("lore", "promise"),
    "greeting": ("promise",),
}
MEMORY_TRIGGER = {"lore": "lore", "promise": "promise", "joke": "joke", "stance_clash": "lore"}
LORE_KIND_FOR_TRIGGER = {
    "crash": "crash_streak",
    "death": "death",
    "win": ("win", "comeback"),
    "cop": "wanted",
}


@dataclass
class Memory:
    id: int
    kind: str
    text: str
    topic: str | None
    persona_id: str | None
    participants: list[str]
    origin_session: str | None
    night: int | None
    count: int
    strength: float
    times_used: int
    last_used_at: float | None
    forgotten: bool
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_row(cls, r: Any) -> Memory:
        return cls(
            id=int(r["id"]),
            kind=str(r["kind"]),
            text=str(r["text"]),
            topic=r["topic"],
            persona_id=r["persona_id"],
            participants=json.loads(r["participants"]) if r["participants"] else [],
            origin_session=r["origin_session"],
            night=int(r["night"]) if r["night"] is not None else None,
            count=int(r["count"] or 1),
            strength=float(r["strength"] or 0.5),
            times_used=int(r["times_used"] or 0),
            last_used_at=r["last_used_at"],
            forgotten=bool(r["forgotten"]),
            data=json.loads(r["data"]) if r["data"] else {},
        )

    @property
    def trigger(self) -> str:
        return MEMORY_TRIGGER[self.kind]

    def public(self) -> dict[str, Any]:
        d = self.__dict__.copy()
        return d


def last_night_phrase(memory_night: int | None, current_night: int | None) -> str:
    if memory_night is None or current_night is None:
        return "a while back"
    gap = current_night - memory_night
    if gap <= 1:
        return "last stream"
    if gap == 2:
        return "two streams ago"
    if gap <= 4:
        return "a few streams back"
    return "way back"


class Recall:
    def __init__(
        self,
        store: MemoryStore,
        cast: Cast,
        clock: Callable[[], float],
        cfg: Callable[[], MemorySection],
        night: Callable[[], int | None],
    ) -> None:
        self.store, self.cast, self.clock, self._cfg, self._night = store, cast, clock, cfg, night
        self.references = 0  # memory lines spoken this night
        self.last_reference_ts = -1e9
        self.topics_clashed: set[str] = set()  # stance clashes already staged this night
        self.log: list[dict[str, Any]] = []

    @property
    def cfg(self) -> MemorySection:
        return self._cfg()

    def reset_session(self) -> None:
        self.references, self.last_reference_ts = 0, -1e9
        self.topics_clashed.clear()

    # -- rationing ------------------------------------------------------------
    def can_reference(self) -> bool:
        cfg = self.cfg
        if not cfg.enabled:
            return False
        if self.references >= cfg.max_references_per_session:
            return False
        return self.clock() - self.last_reference_ts >= cfg.min_gap_s

    def reserve(self) -> None:
        """Count a planned reference now, so two beats planned in the same second cannot both recall."""
        self.references += 1
        self.last_reference_ts = self.clock()

    def release(self) -> None:
        """A planned reference that was never spoken (bank miss, forgotten) gives its slot back."""
        self.references = max(0, self.references - 1)

    # -- reads -------------------------------------------------------------------
    def _rows(self, where: str, args: tuple[Any, ...], limit: int = 20) -> list[Memory]:
        rows = (
            self.store.connect()
            .execute(
                f"SELECT * FROM memories WHERE forgotten=0 AND {where} "
                f"ORDER BY strength DESC, times_used ASC, night DESC, id DESC LIMIT ?",
                (*args, limit),
            )
            .fetchall()
        )
        return [Memory.from_row(r) for r in rows]

    def get(self, memory_id: int) -> Memory | None:
        r = self.store.connect().execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
        return Memory.from_row(r) if r else None

    def is_forgotten(self, memory_id: int) -> bool:
        m = self.get(memory_id)
        return m is None or m.forgotten

    def _fresh(self, mems: list[Memory], current_session: str | None) -> list[Memory]:
        """Not used in the last `reuse_gap_s`, and not from the night that is still running."""
        now = self.clock()
        gap = self.cfg.reuse_gap_s
        return [
            m
            for m in mems
            if (m.last_used_at is None or now - m.last_used_at >= gap)
            and (m.origin_session is None or m.origin_session != current_session)
        ]

    def candidates(
        self,
        trigger: str,
        *,
        topic: str | None = None,
        place: str | None = None,
        session_id: str | None = None,
    ) -> list[Memory]:
        """Memories that fit this reaction, best first. Empty on a first night."""
        out: list[Memory] = []
        for kind in KINDS_FOR_TRIGGER.get(trigger, ()):
            if kind == "joke":
                mems = self._rows("kind='joke' AND count>=2", ())
                motif_trigger = {m.id: m.trigger for m in self.cast.motifs}
                mems = [m for m in mems if motif_trigger.get(m.topic or "") in (trigger, None)]
                if topic:
                    mems.sort(key=lambda m: (m.topic != topic, -m.strength))
            elif kind == "lore":
                mems = self._rows("kind IN ('lore','stance_clash')", ())
                want = LORE_KIND_FOR_TRIGGER.get(trigger)
                if want:
                    wanted = want if isinstance(want, tuple) else (want,)
                    mems.sort(
                        key=lambda m: (
                            m.data.get("kind") not in wanted,
                            place is not None and m.data.get("place") != place,
                            -m.strength,
                        )
                    )
            elif kind == "promise":
                mems = self._rows("kind='promise'", ())
            else:
                mems = []
            out.extend(self._fresh(mems, session_id))
        # Keep order but drop duplicates.
        seen: set[int] = set()
        return [m for m in out if not (m.id in seen or seen.add(m.id))]

    def stat(self, name: str) -> int | None:
        r = (
            self.store.connect()
            .execute("SELECT count FROM memories WHERE kind='stat' AND topic=? AND forgotten=0", (name,))
            .fetchone()
        )
        return int(r["count"]) if r else None

    def persona_nights(self, persona_id: str) -> int:
        r = (
            self.store.connect()
            .execute(
                "SELECT shared_nights FROM relationships WHERE a=? AND b='streamer' ORDER BY shared_nights DESC LIMIT 1",
                (persona_id,),
            )
            .fetchone()
        )
        return int(r["shared_nights"] or 0) if r else 0

    def relationship(self, a: str, b: str) -> dict[str, Any] | None:
        r = (
            self.store.connect()
            .execute("SELECT * FROM relationships WHERE a=? AND b=? ORDER BY strength DESC LIMIT 1", (a, b))
            .fetchone()
        )
        return dict(r) if r else None

    def relationships(self) -> list[dict[str, Any]]:
        rows = (
            self.store.connect()
            .execute("SELECT * FROM relationships ORDER BY strength DESC, a, b")
            .fetchall()
        )
        return [dict(r) for r in rows]

    # -- who should say it -------------------------------------------------------
    def keepers(self, memory: Memory, exclude: set[str] | None = None) -> list[Persona]:
        """Personas most likely to bring this up: its owner, then by interest in its trigger."""
        trig = memory.trigger
        ps = [p for p in self.cast.enabled() if not exclude or p.id not in exclude]
        ps.sort(key=lambda p: (p.id != memory.persona_id, -p.interest(trig)))
        return [p for p in ps if p.interest(trig) >= 0.4 or p.id == memory.persona_id]

    # -- turning a memory into words ---------------------------------------------
    def fill(self, ctx: Context, memory: Memory, persona: Persona | None = None) -> Context:
        """Return a copy of ctx with the slots this memory needs. Everything else is left alone."""
        c = Context(**ctx.__dict__)
        night = self._night()
        c.last_night = last_night_phrase(memory.night, night)
        if memory.kind in ("lore", "stance_clash"):
            c.lore = memory.text
        elif memory.kind == "promise":
            c.promise = memory.text
        elif memory.kind == "joke":
            c.joke = memory.text
            c.count = memory.count
        return c

    def opening_context(self, ctx: Context, persona: Persona) -> Context:
        """Greeting slots: nights attended (only when there is history) and the all-time crash count."""
        c = Context(**ctx.__dict__)
        nights = self.persona_nights(persona.id)
        if nights >= 1:
            c.nights = nights + 1  # tonight included
        total = self.stat("crashes")
        if total:
            c.total_crashes = total + ctx.crashes
        return c

    def mark_used(self, memory: Memory, persona_id: str, session_id: str | None) -> None:
        now = self.clock()
        self.store.connect().execute(
            "UPDATE memories SET last_used_at=?, times_used=times_used+1 WHERE id=?", (now, memory.id)
        )
        self.log.append(
            {
                "ts": now,
                "memory_id": memory.id,
                "kind": memory.kind,
                "persona_id": persona_id,
                "session": session_id,
            }
        )
        if len(self.log) > 200:
            del self.log[:-200]

    # -- editing (the Memory screen) --------------------------------------------------
    def list(
        self,
        kind: str | None = None,
        persona_id: str | None = None,
        q: str | None = None,
        include_forgotten: bool = False,
        limit: int = 200,
    ) -> list[Memory]:
        where, args = ["1=1"], []
        if not include_forgotten:
            where.append("forgotten=0")
        if kind:
            where.append("kind=?")
            args.append(kind)
        if persona_id:
            where.append("(persona_id=? OR participants LIKE ?)")
            args.extend([persona_id, f'%"{persona_id}"%'])
        if q:
            where.append("(text LIKE ? OR topic LIKE ?)")
            args.extend([f"%{q}%", f"%{q}%"])
        rows = (
            self.store.connect()
            .execute(
                f"SELECT * FROM memories WHERE {' AND '.join(where)} ORDER BY night DESC, strength DESC, id DESC LIMIT ?",
                (*args, limit),
            )
            .fetchall()
        )
        return [Memory.from_row(r) for r in rows]

    def summary(self) -> dict[str, Any]:
        con = self.store.connect()
        by_kind = {
            r["kind"]: int(r["n"])
            for r in con.execute("SELECT kind, COUNT(*) AS n FROM memories WHERE forgotten=0 GROUP BY kind")
        }
        forgotten = int(con.execute("SELECT COUNT(*) FROM memories WHERE forgotten=1").fetchone()[0])
        nights = int(
            con.execute("SELECT COUNT(*) FROM sessions WHERE consolidated_at IS NOT NULL").fetchone()[0]
        )
        return {
            "night": self._night(),
            "nights_remembered": nights,
            "by_kind": by_kind,
            "total": sum(by_kind.values()),
            "forgotten": forgotten,
            "references_this_session": self.references,
            "max_references_per_session": self.cfg.max_references_per_session,
            "recent": self.log[-10:],
        }

    def edit(self, memory_id: int, text: str | None = None, strength: float | None = None) -> Memory | None:
        con = self.store.connect()
        if text is not None:
            con.execute(
                "UPDATE memories SET text=?, updated_at=? WHERE id=?",
                (text.strip()[:200], time.time(), memory_id),
            )
        if strength is not None:
            con.execute(
                "UPDATE memories SET strength=?, updated_at=? WHERE id=?",
                (max(0.0, min(1.0, float(strength))), time.time(), memory_id),
            )
        return self.get(memory_id)

    def forget(self, memory_id: int, hard: bool = False) -> bool:
        """Forget everywhere: the row is marked (or removed), Recall stops returning it, and any
        beat step already planned with it skips at perform time (it re-checks here)."""
        con = self.store.connect()
        if hard:
            cur = con.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        else:
            cur = con.execute(
                "UPDATE memories SET forgotten=1, updated_at=? WHERE id=?", (time.time(), memory_id)
            )
        return bool(cur.rowcount)

    def restore(self, memory_id: int) -> bool:
        cur = self.store.connect().execute(
            "UPDATE memories SET forgotten=0, updated_at=? WHERE id=?", (time.time(), memory_id)
        )
        return bool(cur.rowcount)

    def forget_session(self, session_id: str, hard: bool = False) -> int:
        con = self.store.connect()
        if hard:
            cur = con.execute("DELETE FROM memories WHERE origin_session=?", (session_id,))
        else:
            cur = con.execute(
                "UPDATE memories SET forgotten=1, updated_at=? WHERE origin_session=?",
                (time.time(), session_id),
            )
        return int(cur.rowcount)

    def forget_all(self, hard: bool = False) -> int:
        con = self.store.connect()
        if hard:
            n = int(con.execute("DELETE FROM memories").rowcount)
            con.execute("DELETE FROM relationships")
            con.execute("UPDATE sessions SET consolidated_at=NULL")
            return n
        return int(con.execute("UPDATE memories SET forgotten=1, updated_at=?", (time.time(),)).rowcount)
