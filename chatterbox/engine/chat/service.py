"""Chat loop: stimuli -> Director beats -> performed through the BanterEngine, budgeted through the gateway.

speech.final  -> classify trigger + context  -> Director.plan -> Beat
scene.event   -> scene trigger               -> Director.plan -> Beat
silence/ticks -> Director.plan_silence       -> Beat (nudge or bit); due callbacks
Beat steps    -> BanterEngine.pick -> [gateway call if the tier allows; mock echoes the line]
              -> chat.message events (persona, colour, lang, trigger, reply_to, source, cost), persisted,
              -> room record -> Director.observe_chat (future: viewer-to-viewer replies)

The ChatService performs; the Director decides (engine/director/director.py).
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import uuid
from collections.abc import Callable
from typing import Any

from engine.budget.gate import BudgetExceeded, BudgetGate
from engine.budget.governor import paid_calls_allowed
from engine.bus import Event, EventBus
from engine.director.clock import StreamClock
from engine.director.director import SALIENCE, SCENE_TRIGGERS, Beat, Director, Stimulus
from engine.director.room import RoomMessage, RoomState
from engine.memory.recall import MEMORY_TRIGGER, Recall
from engine.memory.store import MemoryStore
from engine.personas.banter import BanterEngine, Context, Pick
from engine.personas.model import Cast, Persona
from engine.providers.base import ProviderError, Request
from engine.providers.gateway import ProviderGateway
from engine.sessions import SessionManager
from engine.settings.config import AppConfig

log = logging.getLogger(__name__)

CARS = (
    "sultan",
    "elegy",
    "kuruma",
    "zentorno",
    "banshee",
    "comet",
    "dominator",
    "buffalo",
    "infernus",
    "adder",
    "bati",
    "sanchez",
)
PLACES = {
    "vinewood": "Vinewood",
    "vespucci": "Vespucci",
    "sandy shores": "Sandy Shores",
    "paleto": "Paleto Bay",
    "del perro": "Del Perro",
    "grove street": "Grove Street",
    "airport": "the airport",
    "mount chiliad": "Mount Chiliad",
    "the pier": "the pier",
    "downtown": "downtown",
    "the beach": "the beach",
}
SPANISH = (
    "no mames",
    "qué",
    "que onda",
    "pero",
    "está",
    "ándale",
    "órale",
    "vamos",
    "mira",
    "wey",
    "güey",
    "ya valió",
    "chale",
    "neta",
    "nombre",
    "compa",
    "híjole",
    "ay no",
    "otra vez",
    "la policía",
    "el carro",
    "jajaja",
)
_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("death", ("wasted", "i died", "i'm dead", "im dead", "killed me", "they got me", "busted")),
    (
        "crash",
        ("crash", "wall", "hit the", "hit a", "rammed", "flipped", "totaled", "pole", "into the truck"),
    ),
    ("cop", ("cops", "police", "stars", "wanted level", "helicopter", "the feds", "five-o")),
    (
        "win",
        (
            "let's go",
            "lets go",
            "got it",
            "nailed",
            "passed",
            "finally",
            "easy money",
            "did it",
            "first try",
        ),
    ),
    ("fail", ("missed", "almost", "stalled", "dropped", "so close", "messed up", "oops")),
    ("story", ("so basically", "one time", "back when", "story time", "this one time", "remember when")),
    ("driving", ("cruising", "drive", "driving", "drift", "top speed", "this car", "the car")),
    ("menu", ("menu", "loading", "garage", "store", "buying", "settings", "outfit")),
]


_NEGATIONS = ("not", "never", "don't", "dont", "without", "didn't", "didnt", "won't", "wont", "no")


def _mentions(low: str, word: str) -> bool:
    """True if the word appears un-negated: "and not crash" or "won't hit the wall" do not count.

    Looks at the three words before the match. "no way" is an intensifier, not a negation.
    """
    start = low.find(word)
    while start != -1:
        before = [b.strip(",.!?") for b in low[:start].split()[-3:]]
        negated = False
        for i, b in enumerate(before):
            if b == "no" and i + 1 < len(before) and before[i + 1] == "way":
                continue
            if b in _NEGATIONS:
                negated = True
        if not negated:
            return True
        start = low.find(word, start + 1)
    return False


def classify(text: str) -> tuple[str, dict[str, Any]]:
    """Trigger + context slots from one utterance. Heuristic on purpose: local, instant, free."""
    low = text.lower().strip()
    extra: dict[str, Any] = {}
    for c in CARS:
        if re.search(rf"\b{c}\b", low):
            extra["car"] = c.capitalize()
            break
    for key, nice in PLACES.items():
        if key in low:
            extra["place"] = nice
            break
    spanish_hits = sum(1 for w in SPANISH if w in low) + sum(1 for ch in low if ch in "áéíóúñ¿¡")
    if spanish_hits >= 2:
        return "spanish", extra
    for trig, words in _RULES:
        if any(_mentions(low, w) for w in words):
            return trig, extra
    if "?" in low:
        return "question", extra
    if extra.get("car"):
        return "driving", extra
    letters = [ch for ch in text if ch.isalpha()]
    if "!!" in text or (len(letters) > 8 and sum(ch.isupper() for ch in letters) / len(letters) > 0.6):
        return "hype", extra
    return "speech", extra


class ChatService:
    def __init__(
        self,
        bus: EventBus,
        gateway: ProviderGateway,
        gate: BudgetGate,
        sessions: SessionManager,
        cast: Cast,
        store: MemoryStore,
        banter: BanterEngine | None = None,
        clock: StreamClock | None = None,
        seed: int | None = None,
        recall: Recall | None = None,
    ) -> None:
        self.bus, self.gateway, self.gate, self.sessions, self.cast, self.store = (
            bus,
            gateway,
            gate,
            sessions,
            cast,
            store,
        )
        self.stream_clock = clock or StreamClock()
        self.clock: Callable[[], float] = self.stream_clock.now
        self.rng = random.Random(seed)
        self.banter = banter or BanterEngine(cast, clock=self.clock, rng=random.Random(seed))
        self.room = RoomState(self.clock)
        self.recall = recall
        self.director = Director(
            cast,
            self.banter,
            self.room,
            lambda: self.cfg.director,
            self.clock,
            random.Random(seed),
            recall=recall,
            memory_cfg=lambda: self.cfg.memory,
        )
        self.director.session_id = lambda: self.sessions.current_id
        self.director.on_held_moment = self._record_moment
        self.opened = False  # the first words of a night get an opening beat
        self.tasks: set[asyncio.Task] = set()
        self.local_replies = 0
        self.provider_replies = 0
        self.beats = 0
        self.on_key_moment: Callable[[Any, int | None], Any] | None = (
            None  # set by the Engine (OBS clip hook)
        )
        self.room.reset()
        bus.subscribe("speech.final", self.on_speech)
        bus.subscribe("scene.event", self.on_scene)
        bus.subscribe("session.started", self._on_session)
        bus.subscribe("session.resumed", self._on_resume)

    # -- wiring ---------------------------------------------------------
    @property
    def cfg(self) -> AppConfig:
        return self.gateway.config_mgr.config

    def apply_config(self, cfg: AppConfig) -> None:
        self.cast.apply_overrides({k: v.model_dump() for k, v in cfg.cast.overrides.items()})

    def _on_session(self, ev: Event) -> None:
        self.room.reset()
        self.opened = False
        if self.recall:
            self.recall.reset_session()

    def _on_resume(self, ev: Event) -> None:
        self.room.streamer_last_speech_ts = self.clock()  # the quiet timer starts over after a pause

    def _record_moment(self, km: Any) -> int | None:
        """A key moment row, whether or not the room got to react to it."""
        if not self.sessions.current_id:
            return None
        cur = self.store.connect().execute(
            "INSERT INTO moments (session_id, ts, title, reaction_score, marked_by, kind, place, car) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (
                self.sessions.current_id,
                self.clock(),
                km.title,
                km.score,
                "director",
                km.kind,
                self.room.place,
                self.room.car,
            ),
        )
        return int(cur.lastrowid) if cur.lastrowid else None

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def on_speech(self, ev: Event) -> None:
        if self.sessions.live:  # paused or no session: the room is off air
            self._spawn(self.respond(ev))

    def on_scene(self, ev: Event) -> None:
        if self.sessions.live:
            self._spawn(self.respond_scene(ev))

    async def drain(self) -> None:
        """Wait for every in-flight reply task (shutdown, tests, the headless runner).

        gather() on a task that is already done completes without yielding (Python 3.13), and the
        task's own done-callback that removes it from the set runs only on the next loop turn, so a
        plain `while tasks: gather(tasks)` can spin forever. Wait only on pending tasks and yield
        once when nothing is pending.
        """
        while self.tasks:
            pending = [t for t in self.tasks if not t.done()]
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            else:
                await asyncio.sleep(0)

    def context(self, minutes: int | None = None, other: str | None = None) -> Context:
        r = self.room
        return Context(
            name=self.cfg.profile.nickname,
            game=self.cfg.profile.game,
            car=r.car,
            place=r.place,
            crashes=r.crashes,
            said=r.last_said,
            minutes=minutes,
            other=other,
        )

    # -- stimuli ----------------------------------------------------------
    async def respond(self, ev: Event) -> None:
        """The streamer spoke (typed, scenario, or STT later)."""
        text = str(ev.data.get("text", ""))
        trigger, extra = classify(text)
        r = self.room
        r.streamer_last_speech_ts = self.clock()
        if self.sessions.current_id and text.strip():
            # The transcript is what memory consolidation and the review read; typed, scenario or STT alike.
            self.store.connect().execute(
                "INSERT INTO transcript_segments (session_id, ts, text, language, source) VALUES (?,?,?,?,?)",
                (self.sessions.current_id, self.clock(), text.strip(), ev.data.get("language"), ev.source),
            )
        if extra.get("car"):
            r.car = extra["car"]
        if extra.get("place"):
            r.place = extra["place"]
        if trigger == "crash" and (not r.crash_ts or self.clock() - r.crash_ts[-1] > 15):
            r.crashes += 1  # the same incident seen on screen and then talked about counts once
            r.crash_ts.append(self.clock())
        if trigger in ("speech", "story", "question", "hype") and 12 <= len(text) <= 90:
            r.last_said = text.strip().rstrip("?!.")
        stim = Stimulus("speech", trigger, text, extra)
        if not self.opened and not r.messages and SALIENCE.get(trigger, 0.4) < 0.6:
            # Ordinary first words get the greeting beat; a crash as the first thing said gets reacted to.
            self.opened = True
            await self.perform(self.director.plan_opening(stim), text)
            return
        self.opened = True
        await self.perform(self.director.plan(stim), text)

    async def respond_scene(self, ev: Event) -> None:
        """Something happened on screen. Today only the scripted scenario sends these; vision later."""
        d = ev.data
        kind = str(d.get("kind", ""))
        r = self.room
        if kind == "location" and d.get("place"):
            r.place = str(d["place"])
        if d.get("car"):
            r.car = str(d["car"])
        if kind == "wanted":
            r.wanted_level = int(d.get("level") or 0)
        if kind == "crash":
            r.crashes += 1
            r.crash_ts.append(self.clock())
        r.scene = kind
        if self.sessions.current_id:
            # Scene events are the record memory consolidation counts (crashes, deaths, wins all-time).
            self.store.connect().execute(
                "INSERT INTO events (session_id, ts, type, data) VALUES (?,?,?,?)",
                (self.sessions.current_id, self.clock(), kind, json.dumps(d)),
            )
        trigger = SCENE_TRIGGERS.get(kind)
        if trigger is None or (kind == "wanted" and r.wanted_level == 0):
            return  # idle and "wanted cleared" set state but are not something to react to
        await self.perform(self.director.plan(Stimulus("scene", trigger, "", dict(d))), "")

    # -- performing a beat -------------------------------------------------
    async def perform(self, beat: Beat | None, in_reply_to: str) -> None:
        if beat is None:
            return
        self.beats += 1
        if beat.note:
            await self.bus.publish(
                Event(
                    type="director.note",
                    data={"text": beat.note, "beat_id": beat.id, "kind": beat.kind},
                    source="director",
                )
            )
        if beat.key_moment and self.sessions.current_id:
            moment_id = self._record_moment(beat.key_moment)
            if self.on_key_moment is not None:
                await self.on_key_moment(beat.key_moment, moment_id)
        prev_id: int | None = None
        prev_trigger: str | None = None  # trigger of the last line actually spoken in this beat
        for step in beat.steps:
            p = self.cast.get(step.persona_id)
            if not p.enabled:
                self.director.pending -= 1
                continue
            if step.reply_to_previous and step.topic and (prev_id is None or prev_trigger != "stance"):
                # A reply in a stance clash answers the opposing stance, not whatever line came before
                # it. If the first stance voice said nothing, the reply is dropped and the topic stays open.
                self.director.pending -= 1
                if self.recall:
                    self.recall.topics_clashed.discard(step.topic)
                continue
            if step.delay_s:
                await self.stream_clock.sleep(step.delay_s)
            other = None
            if step.addressed_to and step.addressed_to != "streamer":
                other = self.cast.get(step.addressed_to).handle
            ctx = self.context(other=other)
            if step.memory is not None:
                # Forget removes everywhere: a step planned before the user forgot the memory skips here.
                if self.recall is None or self.recall.is_forgotten(step.memory.id):
                    self.director.pending -= 1
                    if self.recall:
                        self.recall.release()
                    self.director.note(
                        "memory: skipped, forgotten before it was said", memory_id=step.memory.id
                    )
                    continue
                ctx = self.recall.fill(ctx, step.memory, p)
            if step.opening and self.recall is not None:
                ctx = self.recall.opening_context(ctx, p)
            if step.trigger == "stance" and step.topic:
                op = p.opinion(step.topic)
                ctx.stance = op.stance if op else None
            mid = await self._speak(
                p,
                step.trigger,
                beat,
                in_reply_to,
                pick=step.pick,
                other=other,
                reply_to=prev_id if step.reply_to_previous else None,
                addressed_to=step.addressed_to,
                ctx=ctx,
                memory=step.memory,
                topic=step.topic,
            )
            self.director.pending -= 1
            if mid is not None:
                prev_id, prev_trigger = mid, step.trigger
        if beat.callback_persona and self.room.last_said:
            d = self.cfg.director
            self.banter.schedule_callback(
                self.cast.get(beat.callback_persona),
                self.context(),
                delay_s=beat.callback_delay_s,
                roast_level=d.roast_level,
                language_mix=d.language_mix,
            )

    async def _speak(
        self,
        p: Persona,
        trigger: str,
        beat: Beat,
        in_reply_to: str,
        pick: Pick | None = None,
        other: str | None = None,
        reply_to: int | None = None,
        addressed_to: str | None = None,
        ctx: Context | None = None,
        memory: Any | None = None,
        topic: str | None = None,
    ) -> int | None:
        """Say one line as one persona. Returns the stored message id (None when nothing was said)."""
        d = self.cfg.director
        # Memory, stance and opening lines never fall back to a plain line: if the bank has nothing
        # that fits, the persona says nothing and the memory slot is given back.
        strict = trigger in MEMORY_TRIGGER.values() or trigger in ("stance", "greeting")
        pick = pick or self.banter.pick(
            p,
            trigger,
            ctx or self.context(other=other),
            roast_level=d.roast_level,
            language_mix=d.language_mix,
            fallback_triggers=() if strict else ("speech",),
        )
        if pick is None:
            if memory is not None and self.recall is not None:
                self.recall.release()
            return None  # nothing fresh to say: silence is a valid answer
        if memory is not None and self.recall is not None:
            self.recall.mark_used(memory, p.id, self.sessions.current_id)
            pick.kind = "memory"
        elif trigger == "stance":
            pick.kind = "stance"
        elif beat.kind == "opening":
            pick.kind = "opening"
        sid = self.sessions.current_id
        source, usd, reason = "banter", 0.0, None
        snap = self.gate.snapshot(sid)
        if paid_calls_allowed(snap.tier):
            try:
                resp = await self.gateway.call(
                    Request(
                        role="chat.keymoment" if beat.key_moment else "chat.default",
                        prompt=in_reply_to,
                        system=f"You are {p.handle}.",
                        max_output_tokens=60,
                        options={"persona": p.id, "trigger": trigger, "mock_text": pick.text},
                    ),
                    sid,
                )
                source = f"llm:{resp.provider}"
                usd = self.gateway.pricing.get(resp.model).cost(resp.usage)
                text = resp.text
            except BudgetExceeded as e:
                reason, text = f"budget: {e.scope}", pick.text
            except ProviderError as e:
                reason, text = f"provider: {type(e).__name__}", pick.text
        else:
            reason, text = f"tier: {snap.tier}", pick.text
        if source == "banter":
            self.local_replies += 1
        else:
            self.provider_replies += 1
        now = self.clock()
        km = beat.key_moment.kind if beat.key_moment else None
        mid: int | None = None
        if sid:
            con = self.store.connect()
            cur = con.execute(
                "INSERT INTO chat_messages (session_id, ts, persona_id, text, language, trigger, beat_id, source, role, "
                "reply_to, addressed_to, key_moment, topic, kind, memory_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    sid,
                    now,
                    p.id,
                    text,
                    pick.lang,
                    trigger,
                    beat.id,
                    source,
                    "chat.default",
                    reply_to,
                    addressed_to,
                    km,
                    topic,
                    pick.kind,
                    memory.id if memory is not None else None,
                ),
            )
            mid = int(cur.lastrowid) if cur.lastrowid is not None else None
            con.execute(
                "INSERT INTO persona_state (session_id, persona_id, last_spoke_at, messages) VALUES (?,?,?,1) "
                "ON CONFLICT(session_id, persona_id) DO UPDATE SET last_spoke_at=excluded.last_spoke_at, messages=messages+1",
                (sid, p.id, now),
            )
        rm = RoomMessage(mid, now, p.id, text, trigger, beat.id, reply_to, addressed_to)
        self.room.record(rm)
        await self.bus.publish(
            Event(
                type="chat.message",
                data={
                    "id": mid,
                    "persona_id": p.id,
                    "handle": p.handle,
                    "name": p.name,
                    "color": p.color,
                    "text": text,
                    "lang": pick.lang,
                    "trigger": trigger,
                    "kind": pick.kind,
                    "heat": pick.heat,
                    "source": source,
                    "usd": round(usd, 6),
                    "reason": reason,
                    "beat_id": beat.id,
                    "in_reply_to": in_reply_to[:80],
                    "reply_to": reply_to,
                    "addressed_to": addressed_to,
                    "addressed_handle": other,
                    "key_moment": km,
                    "topic": topic,
                    "memory": (
                        {"id": memory.id, "kind": memory.kind, "night": memory.night, "text": memory.text}
                        if memory is not None
                        else None
                    ),
                },
                source="chat",
            )
        )
        if memory is not None:
            await self.bus.publish(
                Event(
                    type="memory.recalled",
                    data={
                        "memory_id": memory.id,
                        "kind": memory.kind,
                        "text": memory.text,
                        "persona_id": p.id,
                        "message_id": mid,
                    },
                    source="memory",
                )
            )
        # The message is itself a stimulus (future viewer-to-viewer replies plan from here).
        follow = self.director.observe_chat(rm)
        if follow is not None:
            self._spawn(self.perform(follow, text))
        return mid

    # -- time-driven: callbacks, silence policy, bits ---------------------
    async def tick(self) -> None:
        if not self.sessions.live:
            return
        for pick in self.banter.due_callbacks():
            p = self.cast.get(pick.persona_id)
            if self.director.pace_left() <= 0:
                self.director.note("restraint: callback dropped, room at pace cap", persona=p.id)
                continue
            if p.enabled:
                stim = Stimulus("callback", "callback", self.room.last_said or "")
                beat = Beat(uuid.uuid4().hex[:8], "callback", stim, [])
                self.director.pending += 1
                await self._speak(
                    p, "callback", beat, self.room.last_said or "", pick=pick, addressed_to="streamer"
                )
                self.director.pending -= 1
        await self.perform(self.director.plan_silence(), "")

    def tick_interval(self) -> float:
        """Real seconds between ticks: quick while the room is live, slow when nothing is going on."""
        live = self.room.quiet_for() < 90 or self.banter.callbacks or self.director.pending
        base = 1.0 if live else 6.0
        return base / max(1.0, self.stream_clock.speed)

    async def run_ticks(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("chat tick failed")
            await asyncio.sleep(self.tick_interval())

    # -- read side --------------------------------------------------------
    def recent(self, n: int = 50, session_id: str | None = None) -> list[dict[str, Any]]:
        sid = session_id or self.sessions.current_id
        if not sid:
            return []
        rows = (
            self.store.connect()
            .execute(
                "SELECT id, ts, persona_id, text, language, trigger, beat_id, source, reply_to, addressed_to, key_moment, topic, "
                "kind, memory_id FROM chat_messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
                (sid, n),
            )
            .fetchall()
        )
        out = []
        for r in reversed(rows):
            d = dict(r)
            d["lang"] = d.pop("language")  # same key as the live chat.message event
            p = self.cast.personas.get(d["persona_id"])
            d.update({"handle": p.handle if p else d["persona_id"], "color": p.color if p else "#9aa3b5"})
            out.append(d)
        return out

    def persona_stats(self, session_id: str | None = None) -> dict[str, dict[str, Any]]:
        sid = session_id or self.sessions.current_id
        if not sid:
            return {}
        rows = (
            self.store.connect()
            .execute(
                "SELECT persona_id, last_spoke_at, messages FROM persona_state WHERE session_id=?", (sid,)
            )
            .fetchall()
        )
        return {
            r["persona_id"]: {"last_spoke_at": r["last_spoke_at"], "messages": r["messages"]} for r in rows
        }
