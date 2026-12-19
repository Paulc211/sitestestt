"""M3 chat loop: personas answer through the BanterEngine, budgeted through the gateway.

speech.final -> classify trigger + context -> choose speakers (interest x activity x recency x chance)
             -> for each: BanterEngine.pick -> [gateway call if the tier allows; mock echoes the line]
             -> chat.message events (persona, colour, lang, trigger, source, cost), persisted.

Also: callbacks scheduled off things the streamer said, a silence policy that nudges or starts a
scripted bit, and a tick loop that fires both. The full Director (salience model, beats, pacing
caps) arrives in M4; this module already holds the places it plugs into.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
import uuid
from collections.abc import Callable
from typing import Any

from engine.budget.gate import BudgetExceeded, BudgetGate
from engine.budget.governor import paid_calls_allowed
from engine.bus import Event, EventBus
from engine.memory.store import MemoryStore
from engine.personas.banter import BanterEngine, Context, Pick
from engine.personas.model import Cast, Persona
from engine.providers.base import ProviderError, Request
from engine.providers.gateway import ProviderGateway
from engine.sessions import SessionManager
from engine.settings.config import AppConfig

log = logging.getLogger(__name__)

# Rough salience per trigger until the Director's scoring lands in M4.
SALIENCE = {
    "crash": 0.8,
    "death": 0.9,
    "win": 0.8,
    "hype": 0.9,
    "question": 0.7,
    "cop": 0.6,
    "spanish": 0.6,
    "story": 0.5,
    "fail": 0.5,
    "speech": 0.3,
    "driving": 0.3,
    "menu": 0.3,
    "silence": 0.4,
    "greeting": 0.7,
}
MAX_SPEAKERS = {"low": 1, "medium": 2, "high": 3}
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
            "clean",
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
        if any(w in low for w in words):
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
        clock: Callable[[], float] = time.time,
        seed: int | None = None,
    ) -> None:
        self.bus, self.gateway, self.gate, self.sessions, self.cast, self.store = (
            bus,
            gateway,
            gate,
            sessions,
            cast,
            store,
        )
        self.clock = clock
        self.rng = random.Random(seed)
        self.banter = banter or BanterEngine(cast, clock=clock, rng=random.Random(seed))
        self.tasks: set[asyncio.Task] = set()
        self.local_replies = 0
        self.provider_replies = 0
        self.last_speech_ts = clock()
        self.last_nudge_ts = 0.0
        self.last_spoke: dict[str, float] = {}
        self.crashes = 0
        self.last_said: str | None = None
        self.car: str | None = None
        self.place: str | None = None
        bus.subscribe("speech.final", self.on_speech)
        bus.subscribe("session.started", self._on_session)

    # -- wiring ---------------------------------------------------------
    @property
    def cfg(self) -> AppConfig:
        return self.gateway.config_mgr.config

    def apply_config(self, cfg: AppConfig) -> None:
        self.cast.apply_overrides({k: v.model_dump() for k, v in cfg.cast.overrides.items()})

    def _on_session(self, ev: Event) -> None:
        self.crashes, self.last_said, self.car, self.place = 0, None, None, None
        self.last_speech_ts = self.clock()

    def on_speech(self, ev: Event) -> None:
        task = asyncio.create_task(self.respond(ev))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def drain(self) -> None:
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)

    def context(self, minutes: int | None = None, other: str | None = None) -> Context:
        return Context(
            name=self.cfg.profile.nickname,
            game=self.cfg.profile.game,
            car=self.car,
            place=self.place,
            crashes=self.crashes,
            said=self.last_said,
            minutes=minutes,
            other=other,
        )

    # -- who speaks -----------------------------------------------------
    def choose_speakers(
        self, trigger: str, exclude: set[str] | None = None, at_least_one: bool = False
    ) -> list[Persona]:
        """Who reacts. Interest x activity x recency x chance; big moments (or at_least_one) always get a speaker."""
        cfg = self.cfg.director
        sal = SALIENCE.get(trigger, 0.4)
        now = self.clock()
        scored: list[tuple[float, Persona]] = []
        for p in self.cast.enabled():
            if exclude and p.id in exclude:
                continue
            if sal * p.interest(trigger) < p.threshold * 0.4:
                continue  # below this persona's reaction threshold (lurkers mostly stay quiet)
            recency = 0.35 if now - self.last_spoke.get(p.id, 0) < 20 else 1.0
            score = p.interest(trigger) * p.activity * recency * self.rng.uniform(0.6, 1.0)
            scored.append((score, p))
        scored.sort(key=lambda t: t[0], reverse=True)
        k = MAX_SPEAKERS[cfg.activity]
        out: list[Persona] = []
        for score, p in scored[: k + 1]:
            if len(out) >= k:
                break
            chance = min(1.0, score * (1.6 if sal >= 0.6 else 1.0))
            if self.rng.random() < chance:
                out.append(p)
        if not out and scored and (sal >= 0.6 or at_least_one):
            out.append(scored[0][1])  # a big moment always gets at least one reaction
        return out

    # -- the loop -------------------------------------------------------
    async def respond(self, ev: Event) -> None:
        text = str(ev.data.get("text", ""))
        trigger, extra = classify(text)
        self.last_speech_ts = self.clock()
        if extra.get("car"):
            self.car = extra["car"]
        if extra.get("place"):
            self.place = extra["place"]
        if trigger == "crash":
            self.crashes += 1
        if trigger in ("speech", "story", "question", "hype") and 12 <= len(text) <= 90:
            self.last_said = text.strip().rstrip("?!.")
        beat = uuid.uuid4().hex[:8]
        speakers = self.choose_speakers(trigger)
        delay = 0.0
        for p in speakers:
            delay += self.rng.uniform(0.8, 3.0) * self.cfg.director.time_scale
            await self._speak(p, trigger, beat, text, delay)
        # Sometimes someone brings it back up later.
        if self.last_said and trigger in ("speech", "story", "question") and self.rng.random() < 0.25:
            cands = [
                p
                for p in self.cast.enabled()
                if p.interest("callback") >= 0.5 and p.id not in {s.id for s in speakers}
            ]
            if cands:
                p = max(cands, key=lambda q: q.interest("callback") * self.rng.uniform(0.5, 1.0))
                self.banter.schedule_callback(
                    p,
                    self.context(),
                    delay_s=self.rng.uniform(20, 240) * max(self.cfg.director.time_scale, 0.001),
                    roast_level=self.cfg.director.roast_level,
                    language_mix=self.cfg.director.language_mix,
                )

    async def _speak(
        self, p: Persona, trigger: str, beat: str, in_reply_to: str, delay: float, pick: Pick | None = None
    ) -> None:
        d = self.cfg.director
        pick = pick or self.banter.pick(
            p, trigger, self.context(), roast_level=d.roast_level, language_mix=d.language_mix
        )
        if pick is None:
            return  # nothing fresh to say: silence is a valid answer
        if delay:
            await asyncio.sleep(delay)
        sid = self.sessions.current_id
        source, usd, reason = "banter", 0.0, None
        snap = self.gate.snapshot(sid)
        if paid_calls_allowed(snap.tier):
            try:
                resp = await self.gateway.call(
                    Request(
                        role="chat.default",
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
        self.last_spoke[p.id] = now
        if sid:
            con = self.store.connect()
            con.execute(
                "INSERT INTO chat_messages (session_id, ts, persona_id, text, language, trigger, beat_id, source, role) VALUES (?,?,?,?,?,?,?,?,?)",
                (sid, now, p.id, text, pick.lang, trigger, beat, source, "chat.default"),
            )
            con.execute(
                "INSERT INTO persona_state (session_id, persona_id, last_spoke_at, messages) VALUES (?,?,?,1) "
                "ON CONFLICT(session_id, persona_id) DO UPDATE SET last_spoke_at=excluded.last_spoke_at, messages=messages+1",
                (sid, p.id, now),
            )
        await self.bus.publish(
            Event(
                type="chat.message",
                data={
                    "persona_id": p.id,
                    "handle": p.handle,
                    "name": p.name,
                    "color": p.color,
                    "text": text,
                    "lang": pick.lang,
                    "trigger": trigger,
                    "kind": pick.kind,
                    "source": source,
                    "usd": round(usd, 6),
                    "reason": reason,
                    "beat_id": beat,
                    "in_reply_to": in_reply_to[:80],
                },
                source="chat",
            )
        )

    # -- time-driven: callbacks, silence policy, bits ---------------------
    async def tick(self) -> None:
        d = self.cfg.director
        for pick in self.banter.due_callbacks():
            p = self.cast.get(pick.persona_id)
            if p.enabled:
                await self._speak(p, "callback", uuid.uuid4().hex[:8], self.last_said or "", 0.0, pick=pick)
        now = self.clock()
        quiet_for = now - self.last_speech_ts
        nudge_after = d.silence_nudge_minutes * 60
        if quiet_for >= nudge_after and now - self.last_nudge_ts >= nudge_after:
            self.last_nudge_ts = now
            beat = uuid.uuid4().hex[:8]
            bit = self.banter.start_bit("silence") if self.rng.random() < 0.35 else None
            if bit:
                for offset, pick in bit:
                    p = self.cast.get(pick.persona_id)
                    await self._speak(p, "bit", beat, "", offset * d.time_scale, pick=pick)
            else:
                # The nudge exists to break the silence, so it always finds one voice.
                for p in self.choose_speakers("silence", at_least_one=True)[:1]:
                    minutes = max(1, int(quiet_for // 60))
                    pick = self.banter.pick(
                        p,
                        "silence",
                        self.context(minutes=minutes),
                        roast_level=d.roast_level,
                        language_mix=d.language_mix,
                    )
                    if pick:
                        await self._speak(p, "silence", beat, "", 0.0, pick=pick)

    async def run_ticks(self, interval_s: float = 2.0) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("chat tick failed")
            await asyncio.sleep(interval_s)

    # -- read side --------------------------------------------------------
    def recent(self, n: int = 50, session_id: str | None = None) -> list[dict[str, Any]]:
        sid = session_id or self.sessions.current_id
        if not sid:
            return []
        rows = (
            self.store.connect()
            .execute(
                "SELECT ts, persona_id, text, language, trigger, beat_id, source FROM chat_messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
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
