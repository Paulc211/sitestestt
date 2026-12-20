"""BanterEngine: free, local, always-available chat lines in each persona's voice.

Given a persona, a trigger and live context it returns one line: filtered by roast level
and language mix, slot-filled, checked against the anti-repeat memory. It also schedules
callbacks ("he said that last stream too" a few minutes later), starts scripted bits when
the stream is quiet, and reuses running jokes from memory. This is the whole chat in
Phase 1 and the floor under every later phase.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from engine.director.antirepeat import AntiRepeat
from engine.personas.model import Bit, Cast, Line, Persona


@dataclass
class Context:
    """What the lines may refer to. Unknown slots make a line ineligible, never a broken message."""

    name: str = "chief"
    game: str = "GTA"
    car: str | None = None
    place: str | None = None
    crashes: int = 0
    said: str | None = None  # the streamer's most recent notable sentence
    minutes: int | None = None  # minutes of silence
    other: str | None = None  # another persona's handle
    # M6 memory slots: filled by Recall for one step; None keeps memory lines ineligible.
    nights: int | None = None  # nights this persona has attended (filled only from the second night)
    last_night: str | None = None  # "last stream", "two streams ago", ...
    lore: str | None = None
    promise: str | None = None
    joke: str | None = None
    count: int | None = None
    stance: str | None = None
    total_crashes: int | None = None

    def fill(self, line: Line) -> str | None:
        values: dict[str, Any] = {
            "name": self.name,
            "game": self.game,
            "car": self.car,
            "place": self.place,
            "crashes": self.crashes if self.crashes else None,
            "said": self.said,
            "minutes": self.minutes,
            "other": self.other,
            "nights": self.nights,
            "last_night": self.last_night,
            "lore": self.lore,
            "promise": self.promise,
            "joke": self.joke,
            "count": self.count,
            "stance": self.stance,
            "total_crashes": self.total_crashes,
        }
        for s in line.slots:
            if values.get(s) is None:
                return None
        return line.text.format(**{k: v for k, v in values.items() if v is not None})


@dataclass
class Pick:
    persona_id: str
    text: str
    trigger: str
    lang: str
    line_key: str | None = None  # None for callbacks/jokes composed at runtime
    heat: int = 0
    kind: str = "bank"  # bank | callback | bit | joke


@dataclass
class Callback:
    due_ts: float
    persona_id: str
    line: Line
    ctx: Context


@dataclass
class BanterEngine:
    cast: Cast
    antirepeat: AntiRepeat = field(default_factory=AntiRepeat)
    rng: random.Random = field(default_factory=random.Random)
    clock: Callable[[], float] = time.time
    callbacks: list[Callback] = field(default_factory=list)
    bit_last_used: dict[str, float] = field(default_factory=dict)
    misses: int = 0
    hits: int = 0

    # -- language ----------------------------------------------------------
    @staticmethod
    def spanish_probability(persona: Persona, language_mix: int) -> float:
        """Global slider 0..100 scales the persona's own mix: 50 = as written, 0 = English only, 100 = doubled."""
        return max(0.0, min(1.0, persona.voice.language_mix / 100 * (language_mix / 50)))

    def _lang_order(self, persona: Persona, language_mix: int) -> list[str]:
        p_es = self.spanish_probability(persona, language_mix)
        if language_mix == 0:
            return ["en"]
        if language_mix == 100 and persona.voice.language_mix > 0:
            return ["es", "mix", "en"]
        return ["es", "mix", "en"] if self.rng.random() < p_es else ["en", "mix", "es"]

    # -- the main verb -----------------------------------------------------
    def pick(
        self,
        persona: Persona,
        trigger: str,
        ctx: Context,
        *,
        roast_level: int = 60,
        language_mix: int = 50,
        fallback_triggers: tuple[str, ...] = ("speech",),
        record: bool = True,
    ) -> Pick | None:
        for trig in (trigger, *fallback_triggers):
            pool = [ln for ln in persona.lines_for(trig) if ln.heat <= roast_level]
            if not pool:
                continue
            for lang in self._lang_order(persona, language_mix):
                cands = [ln for ln in pool if ln.lang == lang]
                self.rng.shuffle(cands)
                for ln in cands:
                    key = f"{persona.id}:{trig}:{ln.text}"
                    if not self.antirepeat.line_available(key):
                        continue
                    text = ctx.fill(ln)
                    if text is None:
                        continue
                    if not self.antirepeat.text_ok(text, persona.id, persona.catchphrases):
                        continue
                    if record:
                        self.antirepeat.record(key, persona.id, text)
                        self.hits += 1
                    return Pick(persona.id, text, trig, ln.lang, key, ln.heat)
        self.misses += 1
        return None

    def sample(
        self, persona: Persona, trigger: str, n: int, ctx: Context | None = None, roast_level: int = 100
    ) -> list[str]:
        """Preview lines for the Cast screen. Does not touch cooldowns."""
        ctx = ctx or Context(
            car="Sultan", place="Vinewood", crashes=3, said="I'm cracked at this", minutes=4, other="Chuy_505"
        )
        pool = [ln for ln in persona.lines_for(trigger) if ln.heat <= roast_level]
        self.rng.shuffle(pool)
        out = []
        for ln in pool:
            t = ctx.fill(ln)
            if t:
                out.append(t)
            if len(out) >= n:
                break
        return out

    # -- callbacks ---------------------------------------------------------
    def schedule_callback(
        self,
        persona: Persona,
        ctx: Context,
        delay_s: float | None = None,
        roast_level: int = 60,
        language_mix: int = 50,
    ) -> Callback | None:
        if not ctx.said:
            return None
        lines = [ln for ln in persona.lines_for("callback") if "said" in ln.slots and ln.heat <= roast_level]
        if not lines:
            return None
        order = self._lang_order(persona, language_mix)
        lines.sort(key=lambda ln: order.index(ln.lang) if ln.lang in order else 9)
        line = lines[0] if self.rng.random() < 0.7 else self.rng.choice(lines)
        delay = delay_s if delay_s is not None else self.rng.uniform(20, 300)
        cb = Callback(self.clock() + delay, persona.id, line, Context(**ctx.__dict__))
        self.callbacks.append(cb)
        return cb

    def due_callbacks(self) -> list[Pick]:
        now = self.clock()
        due, keep = [], []
        for cb in self.callbacks:
            (due if cb.due_ts <= now else keep).append(cb)
        self.callbacks = keep
        out = []
        for cb in due:
            text = cb.ctx.fill(cb.line)
            if text and self.antirepeat.text_ok(text, cb.persona_id):
                self.antirepeat.record(None, cb.persona_id, text)
                out.append(
                    Pick(cb.persona_id, text, "callback", cb.line.lang, None, cb.line.heat, kind="callback")
                )
        return out

    # -- bits ----------------------------------------------------------------
    def start_bit(
        self, trigger: str = "silence", max_steps: int | None = None
    ) -> list[tuple[float, Pick]] | None:
        """A scripted 2-3 persona exchange, as (delay_from_now, Pick) pairs. None if none is eligible.

        max_steps lets the Director ask only for bits that fit under its pace cap, so a bit it
        cannot afford is neither started nor burnt from its cooldown.
        """
        now = self.clock()
        enabled = {p.id for p in self.cast.enabled()}
        eligible = [
            b
            for b in self.cast.bits
            if b.trigger == trigger
            and b.participants <= enabled
            and now - self.bit_last_used.get(b.id, 0) >= b.cooldown_min * 60
            and (max_steps is None or len(b.steps) <= max_steps)
        ]
        if not eligible:
            return None
        bit: Bit = self.rng.choice(eligible)
        self.bit_last_used[bit.id] = now
        out, t = [], 0.0
        for step in bit.steps:
            t += step.delay_s
            self.antirepeat.record(None, step.persona, step.text)
            out.append((t, Pick(step.persona, step.text, "bit", "en", None, 0, kind="bit")))
        return out

    # -- running jokes (memory table; populated by sessions and, in M6, consolidation) ---------
    def joke(self, persona: Persona, trigger: str, store: Any, min_gap_s: float = 20 * 60) -> Pick | None:
        con = store.connect()
        now = self.clock()
        rows = con.execute(
            "SELECT id, text FROM jokes WHERE trigger=? AND forgotten=0 AND (last_used_at IS NULL OR last_used_at < ?) "
            "ORDER BY times_used ASC, created_at DESC LIMIT 5",
            (trigger, now - min_gap_s),
        ).fetchall()
        if not rows:
            return None
        row = self.rng.choice(rows)
        text = str(row["text"])
        if not self.antirepeat.text_ok(text, persona.id):
            return None
        con.execute("UPDATE jokes SET last_used_at=?, times_used=times_used+1 WHERE id=?", (now, row["id"]))
        self.antirepeat.record(None, persona.id, text)
        return Pick(persona.id, text, trigger, "en", None, 0, kind="joke")

    @staticmethod
    def remember_joke(store: Any, trigger: str, text: str, session_id: str | None) -> None:
        store.connect().execute(
            "INSERT INTO jokes (trigger, text, origin_session, created_at) VALUES (?,?,?,?)",
            (trigger, text, session_id, time.time()),
        )
