"""The Director: turns stimuli into beats, with restraint.

A *stimulus* is anything that could make the room react: the streamer speaking (classified into a
trigger), a scene event (from the scripted scenario now, from vision later), silence, a due
callback, or a message from another persona. A *beat* is the Director's answer: an ordered list of
steps (who speaks, after what delay, with what trigger, answering which message). The ChatService
performs beats; it does not decide them.

Pacing: each activity level has a hard cap of messages per stream-minute. The Director counts what
was said in the last 60 s plus what it has already promised, and plans within what is left. Busy
rooms lower everyone's chance to speak; a key moment may always get one voice.

Conversation (future): a persona's message is itself a stimulus (`kind="chat"`). Today the policy
for it is "listen, do not reply" except inside scripted bits, which already thread messages with
reply_to and addressed_to. Spontaneous viewer-to-viewer talk plugs in at `plan_reply` without
changing the beat model, the performer or the pacing. See docs/adr/0001-conversation-threads.md.

Memory (M6): a step may carry a `Memory` from Recall; the performer fills the persona's bank line
from it. Opening beats greet with history, reactions sometimes recall a joke or a past episode,
silence may recall lore, and a topic with opposite stances can start a two-voice clash. Every
memory reference is rationed by Recall; stance clashes happen at most once per topic per night.
See docs/adr/0002-social-memory.md.
"""

from __future__ import annotations

import random
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from engine.director.keymoments import KeyMoment, KeyMomentDetector
from engine.director.room import RoomMessage, RoomState
from engine.memory.recall import Memory, Recall
from engine.personas.banter import BanterEngine, Pick
from engine.personas.model import Cast, Persona
from engine.settings.config import DirectorSection, MemorySection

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
# A stance clash may start when the streamer is talking about something, never instead of reacting
# to a crash or a death: the event gets its reaction, the debate waits for a conversational moment.
CLASH_TRIGGERS = {"speech", "driving", "question", "story", "menu", "cop", "win", "spanish", "greeting"}
# Scene events (scenario now, vision later) -> the same trigger vocabulary the banks use.
SCENE_TRIGGERS = {
    "crash": "crash",
    "death": "death",
    "win": "win",
    "wanted": "cop",
    "location": "driving",
    "menu": "menu",
}


@dataclass
class Stimulus:
    kind: str  # speech | scene | silence | chat
    trigger: str
    text: str = ""  # what the streamer said (speech) or "" (scene/silence)
    data: dict[str, Any] = field(default_factory=dict)
    source_message_id: int | None = None  # for kind == "chat": the message that is the stimulus


@dataclass
class BeatStep:
    persona_id: str
    trigger: str
    delay_s: float  # stream seconds after the previous step
    pick: Pick | None = None  # pre-chosen text (bits, callbacks); None = pick from the bank when performed
    addressed_to: str | None = None  # persona id or "streamer"
    reply_to_previous: bool = False  # reply_to = the id of the message the previous step produced
    memory: Memory | None = None  # M6: the line is filled from this memory (lore, promise, joke)
    topic: str | None = None  # stance clashes: the topic argued
    opening: bool = False  # greeting with history (nights attended, all-time counts)


@dataclass
class Beat:
    id: str
    kind: str  # reaction | bit | nudge | callback
    stimulus: Stimulus
    steps: list[BeatStep]
    key_moment: KeyMoment | None = None
    callback_persona: str | None = None  # schedule a callback from this persona after the beat
    callback_delay_s: float = 0.0
    note: str | None = None


class Director:
    def __init__(
        self,
        cast: Cast,
        banter: BanterEngine,
        room: RoomState,
        cfg: Callable[[], DirectorSection],
        clock: Callable[[], float],
        rng: random.Random | None = None,
        recall: Recall | None = None,
        memory_cfg: Callable[[], MemorySection] | None = None,
    ) -> None:
        self.cast, self.banter, self.room, self._cfg, self.clock = cast, banter, room, cfg, clock
        self.rng = rng or random.Random()
        self.recall = recall
        self._mcfg = memory_cfg or (lambda: MemorySection())
        self.session_id: Callable[[], str | None] = lambda: None  # set by the ChatService
        self.on_held_moment: Callable[[KeyMoment], None] | None = None  # record a key moment the cap silenced
        self.keymoments = KeyMomentDetector(clock)
        self.pending = 0  # steps promised but not yet spoken; counts against the pace cap
        self.last_nudge_ts = 0.0
        self.notes: deque[dict[str, Any]] = deque(maxlen=50)
        self.moments: list[dict[str, Any]] = []

    @property
    def cfg(self) -> DirectorSection:
        return self._cfg()

    @property
    def mcfg(self) -> MemorySection:
        return self._mcfg()

    def note(self, text: str, **data: Any) -> dict[str, Any]:
        n = {"ts": self.clock(), "text": text, **data}
        self.notes.append(n)
        return n

    # -- pacing -------------------------------------------------------------
    def pace_cap(self) -> int:
        return int(self.cfg.pace[self.cfg.activity])

    def pace_left(self) -> int:
        return self.pace_cap() - self.room.msgs_last(60) - self.pending

    def busyness(self) -> float:
        return min(1.0, (self.room.msgs_last(60) + self.pending) / max(1, self.pace_cap()))

    def delay(self, first: bool) -> float:
        """Stream seconds between messages: human pauses, shorter when the room is hot."""
        base = self.rng.uniform(0.8, 3.0) if first else self.rng.uniform(1.2, 4.0)
        return base * (1.0 - 0.4 * self.room.heat) * self.cfg.time_scale

    # -- who speaks ---------------------------------------------------------
    def choose_speakers(
        self,
        trigger: str,
        salience: float,
        k: int,
        exclude: set[str] | None = None,
        at_least_one: bool = False,
    ) -> list[Persona]:
        """Interest x activity x recency x chance, damped by how busy the room is."""
        now = self.clock()
        damp = 1.0 - 0.6 * self.busyness()
        scored: list[tuple[float, Persona]] = []
        for p in self.cast.enabled():
            if exclude and p.id in exclude:
                continue
            if salience * p.interest(trigger) < p.threshold * 0.4:
                continue  # below this persona's reaction threshold (lurkers mostly stay quiet)
            recency = 0.35 if now - self.room.last_spoke(p.id) < 20 else 1.0
            score = p.interest(trigger) * p.activity * recency * self.rng.uniform(0.6, 1.0)
            scored.append((score, p))
        scored.sort(key=lambda t: t[0], reverse=True)
        out: list[Persona] = []
        for score, p in scored[: k + 1]:
            if len(out) >= k:
                break
            chance = min(1.0, score * (1.6 if salience >= 0.6 else 1.0)) * damp
            if self.rng.random() < chance:
                out.append(p)
        if not out and scored and (salience >= 0.6 or at_least_one):
            out.append(scored[0][1])  # a big moment always gets at least one reaction
        return out

    # -- planning -----------------------------------------------------------
    def plan(self, stim: Stimulus) -> Beat | None:
        if stim.kind == "chat":
            return self.plan_reply(stim)
        if stim.kind == "silence":
            return self.plan_silence()
        return self._plan_reaction(stim)

    def _plan_reaction(self, stim: Stimulus) -> Beat | None:
        cfg = self.cfg
        self.room.stimuli += 1
        trigger = stim.trigger
        km = self.keymoments.observe(trigger, self.room, stim.data) if cfg.key_moments else None
        salience = 1.0 if km else SALIENCE.get(trigger, 0.4)
        if salience >= 0.6:
            self.room.bump_heat(0.5 if km else 0.2)
        k = MAX_SPEAKERS[cfg.activity] + (1 if km else 0)
        left = self.pace_left()
        if left <= 0:
            # The cap is a hard promise to the user, key moment or not. The moment is still recorded
            # (callbacks and the review can bring it back up later).
            self.room.zero_message_stimuli += 1
            what = f"key moment held ({km.title})" if km else "room at pace cap"
            self.note(f"restraint: {what} ({self.pace_cap()}/min)", trigger=trigger)
            if km:
                self.moments.append(
                    {"ts": self.clock(), "kind": km.kind, "title": km.title, "score": km.score}
                )
                if self.on_held_moment is not None:
                    self.on_held_moment(km)  # it still happened; memory and the review should know
            return None
        k = max(1, min(k, left, 4))
        speakers = self.choose_speakers(trigger, salience, k)
        topic = self.topic_for(stim) if trigger in CLASH_TRIGGERS else None
        clash = self._stance_pair(topic, left, km) if topic else None
        if not speakers and not clash:
            self.room.zero_message_stimuli += 1
            return None
        beat = Beat(uuid.uuid4().hex[:8], "reaction", stim, [], key_moment=km)
        if clash:
            # Two voices that hold opposite stances on the topic: the first memory-driven
            # persona-to-persona exchange. One plain reaction may lead in if the cap allows.
            a, b = clash
            speakers = [p for p in speakers if p.id not in (a.id, b.id)][: max(0, min(left - 2, 1))]
            for i, p in enumerate(speakers):
                beat.steps.append(BeatStep(p.id, trigger, self.delay(i == 0), addressed_to="streamer"))
            beat.steps.append(
                BeatStep(a.id, "stance", self.delay(not speakers), addressed_to="streamer", topic=topic)
            )
            beat.steps.append(
                BeatStep(
                    b.id, "stance", self.delay(False), addressed_to=a.id, reply_to_previous=True, topic=topic
                )
            )
            if self.recall:
                self.recall.topics_clashed.add(topic)
            beat.note = f"stance clash: {a.handle} vs {b.handle} on {topic}"
            self.note(beat.note, topic=topic, pair=[a.id, b.id])
        else:
            for i, p in enumerate(speakers):
                beat.steps.append(BeatStep(p.id, trigger, self.delay(i == 0), addressed_to="streamer"))
            self._add_memory(beat, trigger, stim)
        self.pending += len(beat.steps)
        if km:
            beat.note = f"key moment: {km.title}"
            self.note(beat.note, kind=km.kind, score=km.score, speakers=[p.id for p in speakers])
            self.moments.append({"ts": self.clock(), "kind": km.kind, "title": km.title, "score": km.score})
        # Sometimes someone brings it back up later: more likely after a key moment.
        p_cb = (
            0.6
            if km
            else (0.25 if stim.kind == "speech" and trigger in ("speech", "story", "question") else 0.0)
        )
        if self.room.last_said and self.rng.random() < p_cb:
            taken = {p.id for p in speakers}
            cands = [p for p in self.cast.enabled() if p.interest("callback") >= 0.5 and p.id not in taken]
            if cands:
                who = max(cands, key=lambda q: q.interest("callback") * self.rng.uniform(0.5, 1.0))
                beat.callback_persona = who.id
                beat.callback_delay_s = self.rng.uniform(20, 240) * max(cfg.time_scale, 0.001)
        return beat

    def plan_silence(self) -> Beat | None:
        """After silence_nudge_minutes of quiet: a bit (35%) or one nudge; never twice per quiet period."""
        cfg = self.cfg
        now = self.clock()
        nudge_after = cfg.silence_nudge_minutes * 60
        if self.room.quiet_for() < nudge_after or now - self.last_nudge_ts < nudge_after:
            return None
        self.last_nudge_ts = now
        stim = Stimulus("silence", "silence", data={"quiet_for_s": self.room.quiet_for()})
        if self.pace_left() <= 0:
            self.note("restraint: silence nudge skipped, room at pace cap")
            return None
        bit = (
            self.banter.start_bit("silence", max_steps=self.pace_left()) if self.rng.random() < 0.35 else None
        )
        if bit:
            beat = Beat(uuid.uuid4().hex[:8], "bit", stim, [], note="bit")
            prev: str | None = None
            t_prev = 0.0
            for t, pick in bit:
                beat.steps.append(
                    BeatStep(
                        pick.persona_id,
                        "bit",
                        (t - t_prev) * cfg.time_scale,
                        pick=pick,
                        addressed_to=prev,
                        reply_to_previous=prev is not None,
                    )
                )
                prev, t_prev = pick.persona_id, t
            self.pending += len(beat.steps)
            self.note("silence: starting a bit", participants=sorted({s.persona_id for s in beat.steps}))
            return beat
        mem = self._memory_for("silence", None) if self.rng.random() < 0.4 else None
        if mem:
            keepers = self.recall.keepers(mem) if self.recall else []
            if keepers and self.recall:
                who = keepers[0]
                self.recall.reserve()
                beat = Beat(
                    uuid.uuid4().hex[:8],
                    "nudge",
                    stim,
                    [BeatStep(who.id, mem.trigger, 0.0, addressed_to="streamer", memory=mem)],
                    note=f"silence: {who.handle} brings up {mem.text}",
                )
                self.pending += 1
                self.note(beat.note or "", memory_id=mem.id)
                return beat
        speakers = self.choose_speakers("silence", SALIENCE["silence"], 1, at_least_one=True)
        if not speakers:
            return None
        beat = Beat(
            uuid.uuid4().hex[:8],
            "nudge",
            stim,
            [BeatStep(speakers[0].id, "silence", 0.0, addressed_to="streamer")],
        )
        self.pending += 1
        self.note(f"silence: {speakers[0].handle} nudges after {int(self.room.quiet_for() // 60)} min")
        return beat

    # -- memory (M6) ------------------------------------------------------------
    def topic_for(self, stim: Stimulus) -> str | None:
        """A stance topic the stimulus is about, if the cast holds opinions on it."""
        topics = self.cast.topics()
        low = stim.text.lower()
        car = (
            (stim.data.get("car") or self.room.car or "")
            if stim.trigger in ("driving", "crash", "speech", "win")
            else ""
        )
        if car and car.lower() in topics and (car.lower() in low or stim.kind == "scene"):
            return car.lower()
        if stim.trigger == "cop" and "cops" in topics:
            return "cops"
        if "tunnel" in low and "tunnel" in topics:
            return "tunnel"
        place = (stim.data.get("place") or "").lower().replace(" ", "_")
        if place and place in topics:
            return place
        if "skill" in topics and any(
            w in low for w in ("improving", "getting better", "told you", "i'm cracked", "im cracked")
        ):
            return "skill"
        return None

    def _stance_pair(self, topic: str, left: int, km: KeyMoment | None) -> tuple[Persona, Persona] | None:
        if self.recall is None or km is not None or left < 2:
            return None
        if (
            topic in self.recall.topics_clashed
            or len(self.recall.topics_clashed) >= self.mcfg.max_clashes_per_session
        ):
            return None
        if self.rng.random() >= self.mcfg.stance_clash_chance:
            return None
        pairs = self.cast.stance_pairs(topic)
        if not pairs:
            return None
        a, b = self.rng.choice(pairs)
        return (a, b) if self.rng.random() < 0.5 else (b, a)

    def _motif_in(self, text: str) -> str | None:
        low = text.lower()
        for m in self.cast.motifs:
            if any(k in low for k in m.keywords):
                return m.id
        return None

    def _memory_for(self, trigger: str, stim: Stimulus | None) -> Memory | None:
        if self.recall is None or not self.recall.can_reference():
            return None
        cands = self.recall.candidates(
            trigger,
            topic=self._motif_in(stim.text) if stim else None,
            place=self.room.place,
            session_id=self.session_id(),
        )
        return cands[0] if cands else None

    def _add_memory(self, beat: Beat, trigger: str, stim: Stimulus) -> None:
        """Sometimes one voice in a reaction recalls something instead of a plain line."""
        if self.recall is None or not beat.steps or self.rng.random() >= self.mcfg.reference_chance:
            return
        mem = self._memory_for(trigger, stim)
        if mem is None:
            return
        keepers = self.recall.keepers(mem)
        if not keepers:
            return
        keeper_ids = [p.id for p in keepers]
        step = next((st for st in beat.steps if st.persona_id in keeper_ids), None)
        if step is None:
            step = beat.steps[-1]  # the last voice becomes the keeper's
            taken = {st.persona_id for st in beat.steps}
            free = [p for p in keepers if p.id not in taken]
            if not free:
                return
            step.persona_id = free[0].id
        step.trigger, step.memory = mem.trigger, mem
        self.recall.reserve()
        beat.note = (
            beat.note + "; " if beat.note else ""
        ) + f"{self.cast.get(step.persona_id).handle} recalls {mem.text}"
        self.note(
            f"memory: {self.cast.get(step.persona_id).handle} brings up {mem.text}",
            memory_id=mem.id,
            kind=mem.kind,
        )

    def plan_opening(self, stim: Stimulus) -> Beat | None:
        """The first words of a night: a greeting beat, with history from the second night on."""
        left = self.pace_left()
        if left <= 0:
            return None
        k = max(1, min(MAX_SPEAKERS[self.cfg.activity] + 1, left, 4))
        speakers = self.choose_speakers("greeting", SALIENCE["greeting"], k, at_least_one=True)
        if not speakers:
            return None
        beat = Beat(uuid.uuid4().hex[:8], "opening", stim, [], note="opening")
        for i, p in enumerate(speakers):
            beat.steps.append(
                BeatStep(p.id, "greeting", self.delay(i == 0), addressed_to="streamer", opening=True)
            )
        if self.recall and len(beat.steps) < left:
            mem = self._memory_for("greeting", None)  # last night's promise, if any
            if mem:
                taken = {st.persona_id for st in beat.steps}
                keepers = self.recall.keepers(mem, exclude=taken) or self.recall.keepers(mem)
                if keepers:
                    self.recall.reserve()
                    beat.steps.append(
                        BeatStep(
                            keepers[0].id, mem.trigger, self.delay(False), addressed_to="streamer", memory=mem
                        )
                    )
                    beat.note = f"opening; {keepers[0].handle} brings up {mem.text}"
        self.pending += len(beat.steps)
        self.note(beat.note or "opening", speakers=[st.persona_id for st in beat.steps])
        return beat

    def plan_reply(self, stim: Stimulus) -> Beat | None:
        """A persona's message as a stimulus. Policy today: listen, remember, do not reply.

        This is the extension point for spontaneous viewer-to-viewer conversation. The room record
        already carries who said what to whom; the beat model already carries reply_to and
        addressed_to; pacing already counts every step. What is missing is content: reply lines
        written for persona pairs (or a model with thread context), plus a thread-depth limit.
        """
        return None

    def observe_chat(self, m: RoomMessage) -> Beat | None:
        return self.plan(Stimulus("chat", m.trigger, m.text, source_message_id=m.id))

    # -- read side ----------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        cfg = self.cfg
        return {
            "activity": cfg.activity,
            "language_mix": cfg.language_mix,
            "roast_level": cfg.roast_level,
            "pace_cap_per_min": self.pace_cap(),
            "pace_left": max(0, self.pace_left()),
            "busyness": round(self.busyness(), 2),
            "pending_steps": self.pending,
            "notes": list(self.notes)[-12:],
            "moments": self.moments[-10:],
            "room": self.room.snapshot(),
            "memory": {
                "references": self.recall.references if self.recall else 0,
                "topics_clashed": sorted(self.recall.topics_clashed) if self.recall else [],
            },
        }
