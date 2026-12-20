"""The post-session review: what the night looked like from the room's side.

Everything here is measured from what the engine stored while the session ran: your transcript, the
chat log with its threads, scene events and moments. No model reads the lines. The unit of analysis
is the *exchange* (one Director beat and the replies hanging off it), scored for how much of a room
it made: how many voices, whether anyone answered anyone, how fast it came, whether it carried a
callback, a bit, a clash or a memory, and whether it was the third crash in a row.

From the exchanges the review derives what drove the room (you, the game, or the audience on its
own), what fell flat (a story nobody picked up, a question you talked over, a nudge you never
answered, dead air), when it read as a conversation rather than stacked one-liners, and which
personas worked together. The tips are rules over those findings (`engine/coach/tips.py`).

Heuristic on purpose: local, instant, free, and honest about being measured from structure and
timing. The `coaching` model role is where this becomes prose in Phase 2; in Phase 1 it is a mock.
"""

from __future__ import annotations

import itertools
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from engine.chat.service import classify
from engine.director.director import SALIENCE
from engine.memory.consolidate import STORY_MARKERS
from engine.memory.store import MemoryStore
from engine.personas.model import Cast

REVIEW_VERSION = 1

# What a line was reacting to: a game event, you, or the audience keeping itself company.
GAME_TRIGGERS = {"crash", "death", "win", "cop", "driving", "menu"}
AUDIENCE_KINDS = {"bit", "callback", "joke"}
AUDIENCE_TRIGGERS = {"silence", "bit", "callback"}
YOU_BIDS = {"story", "question", "spanish", "hype", "greeting"}  # things you say that ask for a reaction
CHAT_ADDRESS_RE = re.compile(r"\bchat\b", re.IGNORECASE)
TEXTURE_KINDS = {"memory", "stance", "bit", "callback", "joke"}
ATTACH_S = 20.0  # a line within this long after a stimulus is reacting to it
NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "ten": 10, "a": 1, "a couple of": 2}
AWAY_RE = re.compile(
    r"\b(brb|be right back|grab (?:some )?water|bathroom|one sec|gonna grab|step away)\b", re.IGNORECASE
)
AWAY_MINUTES_RE = re.compile(
    r"\b(\d+|one|two|three|four|five|ten|a couple of|a)\s*(?:min|mins|minute|minutes)\b", re.IGNORECASE
)


def mmss(t: float) -> str:
    t = max(0.0, t)
    return f"{int(t // 60)}:{int(t % 60):02d}"


@dataclass
class Msg:
    id: int
    t: float
    persona_id: str
    text: str
    lang: str | None
    trigger: str
    beat_id: str
    reply_to: int | None
    addressed_to: str | None
    key_moment: str | None
    topic: str | None
    kind: str | None
    memory_id: int | None


@dataclass
class Speech:
    t: float
    text: str
    lang: str | None
    trigger: str
    salience: float
    question: bool

    @property
    def bid(self) -> bool:
        """Something you said that asks the room for a reaction: a question, a story, Spanish, talking to chat."""
        low = self.text.lower()
        return (
            self.trigger in YOU_BIDS
            or self.question
            or any(k in low for k in STORY_MARKERS)
            or bool(CHAT_ADDRESS_RE.search(low))
            or (self.lang or "") in ("es", "mix")
        )


@dataclass
class Scene:
    t: float
    kind: str
    data: dict[str, Any]


@dataclass
class Exchange:
    """One beat plus whatever replied to it. The unit the review scores."""

    beat_id: str
    msgs: list[Msg]
    cause: str = "audience"  # you | game | audience
    cause_text: str = ""  # what started it, readable
    cause_t: float | None = None
    cause_trigger: str = ""
    score: float = 0.0
    voices: int = 0
    depth: int = 1
    cross: int = 0
    texture: list[str] = field(default_factory=list)
    key_moment: str | None = None
    repeated: bool = False
    conversational: bool = False
    you_answered: bool = False

    @property
    def t(self) -> float:
        return self.msgs[0].t

    @property
    def end(self) -> float:
        return self.msgs[-1].t

    def personas(self) -> list[str]:
        out: list[str] = []
        for m in self.msgs:
            if m.persona_id not in out:
                out.append(m.persona_id)
        return out

    def public(self, cast: Cast, quote: int = 3) -> dict[str, Any]:
        return {
            "beat_id": self.beat_id,
            "t": round(self.t, 1),
            "at": mmss(self.t),
            "cause": self.cause,
            "cause_text": self.cause_text,
            "cause_trigger": self.cause_trigger,
            "score": round(self.score, 2),
            "voices": self.voices,
            "depth": self.depth,
            "cross": self.cross,
            "texture": self.texture,
            "key_moment": self.key_moment,
            "repeated": self.repeated,
            "conversational": self.conversational,
            "you_answered": self.you_answered,
            "messages": len(self.msgs),
            "lines": [
                {
                    "handle": _handle(cast, m.persona_id),
                    "color": _color(cast, m.persona_id),
                    "text": m.text,
                    "reply": bool(m.reply_to),
                    "to": _handle(cast, m.addressed_to)
                    if m.addressed_to and m.addressed_to != "streamer"
                    else None,
                    "kind": m.kind,
                }
                for m in self.msgs[:quote]
            ],
        }


def _handle(cast: Cast, pid: str | None) -> str:
    if not pid:
        return ""
    p = cast.personas.get(pid)
    return p.handle if p else pid


def _color(cast: Cast, pid: str) -> str:
    p = cast.personas.get(pid)
    return p.color if p else "#9aa3b5"


class SessionData:
    """Everything the review reads about one session, on a session-relative clock."""

    def __init__(self, store: MemoryStore, session_id: str, defaults: dict[str, Any] | None = None) -> None:
        con = store.connect()
        row = con.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            raise KeyError(session_id)
        self.session = dict(row)
        self.summary = json.loads(self.session.get("summary") or "{}")
        # The config as it was when the session started; today's config fills any gap (old rows, tools).
        snap = {**(defaults or {}), **json.loads(self.session.get("config_snapshot") or "{}")}
        d = snap.get("director") or {}
        self.activity = d.get("activity", "medium")
        self.pace_cap = int((d.get("pace") or {}).get(self.activity, 8))
        self.overrides = (snap.get("cast") or {}).get("overrides") or {}
        msgs = con.execute(
            "SELECT * FROM chat_messages WHERE session_id=? ORDER BY ts, id", (session_id,)
        ).fetchall()
        speech = con.execute(
            "SELECT * FROM transcript_segments WHERE session_id=? ORDER BY ts, id", (session_id,)
        ).fetchall()
        scenes = con.execute(
            "SELECT * FROM events WHERE session_id=? ORDER BY ts, id", (session_id,)
        ).fetchall()
        times = [r["ts"] for r in (*msgs, *speech, *scenes)]
        self.t0 = min(times) if times else float(self.session["started_at"])
        self.msgs = [
            Msg(
                int(r["id"]),
                r["ts"] - self.t0,
                r["persona_id"],
                r["text"],
                r["language"],
                r["trigger"] or "speech",
                r["beat_id"] or f"m{r['id']}",
                r["reply_to"],
                r["addressed_to"],
                r["key_moment"],
                r["topic"],
                r["kind"],
                r["memory_id"],
            )
            for r in msgs
        ]
        self.speech: list[Speech] = []
        for r in speech:
            trig, _ = classify(r["text"])
            self.speech.append(
                Speech(
                    r["ts"] - self.t0,
                    r["text"],
                    r["language"],
                    trig,
                    SALIENCE.get(trig, 0.4),
                    "?" in r["text"] or trig == "question",
                )
            )
        self.scenes = [Scene(r["ts"] - self.t0, r["type"], json.loads(r["data"] or "{}")) for r in scenes]
        last = max(
            [*(m.t for m in self.msgs), *(s.t for s in self.speech), *(s.t for s in self.scenes)], default=0.0
        )
        dur = float(self.summary.get("duration_s") or 0.0)
        self.duration = max(dur, last + 1.0)
        self.moments = [
            dict(r)
            for r in con.execute("SELECT * FROM moments WHERE session_id=? ORDER BY ts", (session_id,))
        ]
        night = int(self.session.get("night") or 0)
        self.memories = []
        for r in con.execute(
            "SELECT id, kind, text, topic, persona_id, count, data, origin_session FROM memories "
            "WHERE forgotten=0 AND kind IN ('lore','promise','joke','stance_clash') ORDER BY kind, id"
        ):
            nights = json.loads(r["data"] or "{}").get("nights") or []
            if r["origin_session"] == session_id or night in nights:
                self.memories.append(dict(r))

    def persona_enabled(self, pid: str) -> bool:
        o = self.overrides.get(pid) or {}
        return o.get("enabled") is not False


# -- exchanges ------------------------------------------------------------------------------
def build_exchanges(data: SessionData) -> list[Exchange]:
    by_beat: dict[str, list[Msg]] = defaultdict(list)
    for m in data.msgs:
        by_beat[m.beat_id].append(m)
    # Replies across beats (none today: plan_reply is listen-only) still join the exchange they answer.
    owner: dict[int, str] = {}
    for bid, ms in by_beat.items():
        for m in ms:
            owner[m.id] = bid
    merged: dict[str, str] = {}
    for bid, ms in list(by_beat.items()):
        for m in ms:
            if m.reply_to and owner.get(m.reply_to) and owner[m.reply_to] != bid:
                merged[bid] = owner[m.reply_to]
    for src, dst in merged.items():
        by_beat[dst].extend(by_beat.pop(src))
    exchanges = [Exchange(bid, sorted(ms, key=lambda m: (m.t, m.id))) for bid, ms in by_beat.items()]
    exchanges.sort(key=lambda e: e.t)
    for i, e in enumerate(exchanges):
        _attribute(e, data)
        _measure(e, data, exchanges[max(0, i - 2) : i])
    return exchanges


def _attribute(e: Exchange, data: SessionData) -> None:
    """Who started it: a scene event, something you said, or the audience by itself."""
    first = e.msgs[0]
    kinds = {m.kind for m in e.msgs}
    trig = first.trigger
    e.cause_trigger = trig
    if kinds & AUDIENCE_KINDS or trig in AUDIENCE_TRIGGERS:
        e.cause = "audience"
        if trig == "silence":
            e.cause_text = "a nudge after a quiet stretch"
        elif "bit" in kinds or trig == "bit":
            e.cause_text = "a bit they started on their own"
        elif "callback" in kinds or trig == "callback":
            e.cause_text = "a callback to something you said earlier"
        else:
            e.cause_text = "the audience on its own"
        e.cause_trigger = "audience"
        return
    scene = _latest(data.scenes, first.t, lambda s: _scene_matches(s, trig))
    said = _latest(data.speech, first.t, lambda s: True)
    if scene is not None and (said is None or scene.t >= said.t - 2.0):
        e.cause, e.cause_t = "game", scene.t
        e.cause_text = _scene_text(scene)
        return
    if said is not None:
        e.cause, e.cause_t = "you", said.t
        e.cause_text = f"you: \u201c{said.text}\u201d"
        e.cause_trigger = said.trigger if said.trigger != "speech" else trig
        return
    e.cause, e.cause_text = "audience", "the audience on its own"


def _scene_matches(s: Scene, trig: str) -> bool:
    return {
        "crash": "crash",
        "death": "death",
        "win": "win",
        "wanted": "cop",
        "location": "driving",
        "menu": "menu",
    }.get(s.kind) == trig


def _scene_text(s: Scene) -> str:
    if s.kind == "wanted":
        return f"wanted level {s.data.get('level', '?')}"
    if s.kind == "location":
        return f"arriving in {s.data.get('place', 'a new place')}"
    return {"crash": "a crash", "death": "a death", "win": "a mission passed", "menu": "the menu"}.get(
        s.kind, s.kind
    )


def _latest(items: list, before: float, ok) -> Any | None:
    best = None
    for it in items:
        if it.t > before + 0.5:
            break
        if before - it.t <= ATTACH_S and ok(it):
            best = it
    return best


def _measure(e: Exchange, data: SessionData, previous: list[Exchange]) -> None:
    ids = {m.id for m in e.msgs}
    e.voices = len(e.personas())
    # Longest reply chain inside the exchange.
    depth_of: dict[int, int] = {}
    for m in e.msgs:
        depth_of[m.id] = depth_of.get(m.reply_to, 0) + 1 if m.reply_to in ids else 1
    e.depth = max(depth_of.values(), default=1)
    e.cross = sum(1 for m in e.msgs if m.addressed_to and m.addressed_to != "streamer")
    e.key_moment = next((m.key_moment for m in e.msgs if m.key_moment), None)
    tex: list[str] = []
    for m in e.msgs:
        if m.kind in TEXTURE_KINDS and m.kind not in tex:
            tex.append(m.kind)
    # Answering your Spanish in Spanish is texture too.
    if e.cause == "you" and e.cause_t is not None:
        said = next((s for s in data.speech if abs(s.t - e.cause_t) < 0.01), None)
        if said and said.trigger == "spanish" and any((m.lang or "en") != "en" for m in e.msgs):
            tex.append("spanish")
    e.texture = tex
    quick = 0.0
    if e.cause_t is not None:
        dt = e.t - e.cause_t
        quick = 1.0 if dt <= 6 else 0.5 if dt <= 15 else 0.0
    same = [
        p
        for p in previous
        if p.cause_trigger == e.cause_trigger and e.t - p.t <= 180 and p.cause != "audience"
    ]
    e.repeated = e.cause != "audience" and len(same) >= 2
    score = (
        0.25 * min(e.voices, 3) / 3
        + 0.25 * min(e.depth - 1, 2) / 2
        + 0.15 * (1 if e.cross else 0)
        + 0.15 * (1 if tex else 0)
        + 0.10 * quick
        + 0.10 * (1 if e.key_moment else 0)
    )
    if e.repeated:
        score *= 0.75
    e.score = round(min(1.0, score), 3)
    # Did you answer the room? Speech within 30 s after a line aimed at you that asked something.
    asked = [
        m
        for m in e.msgs
        if (m.addressed_to in (None, "streamer")) and ("?" in m.text or m.trigger == "silence")
    ]
    if asked:
        t_ask = asked[0].t
        e.you_answered = any(
            t_ask < s.t <= t_ask + 30 and s.trigger in ("speech", "story", "question", "spanish", "hype")
            for s in data.speech
        )
    e.conversational = e.depth >= 2 or e.cross > 0 or e.you_answered


# -- the review -------------------------------------------------------------------------------
def analyze(data: SessionData, cast: Cast, cfg: Any) -> dict[str, Any]:
    ex = build_exchanges(data)
    bins = _bins(data, ex, int(cfg.bin_s))
    drivers = _drivers(ex)
    flat = _flat_spots(data, ex, cfg, cast)
    natural = _natural(data, ex, bins, cast)
    chemistry = _chemistry(data, ex, cast)
    highlights = _highlights(ex, cast, int(cfg.highlights))
    scorecard = _scorecard(data, ex, drivers, flat, natural)
    return {
        "version": REVIEW_VERSION,
        "session_id": data.session["id"],
        "title": data.session.get("title"),
        "night": data.session.get("night"),
        "duration_s": round(data.duration, 1),
        "state": data.session.get("state"),
        "scorecard": scorecard,
        "drivers": drivers,
        "timeline": bins,
        "highlights": highlights,
        "flat": flat,
        "natural": natural,
        "chemistry": chemistry,
        "remembers": _remembers(data, cast),
        "exchanges": len(ex),
        "method": (
            "Measured from thread structure and timing in the stored log: voices per exchange, reply chains, "
            "who addressed whom, how fast the room answered, callbacks and clashes. No model read the lines."
        ),
    }


def _bins(data: SessionData, ex: list[Exchange], bin_s: int) -> list[dict[str, Any]]:
    n = max(1, int(data.duration // bin_s) + 1)
    out = [
        {
            "i": i,
            "t": i * bin_s,
            "at": mmss(i * bin_s),
            "messages": 0,
            "speech": 0,
            "scene": 0,
            "you": 0,
            "game": 0,
            "audience": 0,
            "conversational": 0,
            "best": 0.0,
            "key_moments": [],
            "driver": "quiet",
        }
        for i in range(n)
    ]
    for s in data.speech:
        out[min(n - 1, int(s.t // bin_s))]["speech"] += 1
    for s in data.scenes:
        out[min(n - 1, int(s.t // bin_s))]["scene"] += 1
    for e in ex:
        for m in e.msgs:
            b = out[min(n - 1, int(m.t // bin_s))]
            b["messages"] += 1
            b[e.cause] += 1
            if e.conversational:
                b["conversational"] += 1
        b = out[min(n - 1, int(e.t // bin_s))]
        b["best"] = max(b["best"], e.score)
        if e.key_moment and e.key_moment not in b["key_moments"]:
            b["key_moments"].append(e.key_moment)
    for b in out:
        if b["messages"]:
            b["driver"] = max(("you", "game", "audience"), key=lambda k: b[k])
        b["best"] = round(b["best"], 2)
    return out


def _drivers(ex: list[Exchange]) -> dict[str, Any]:
    total = sum(len(e.msgs) for e in ex) or 1
    out: dict[str, Any] = {}
    for c in ("you", "game", "audience"):
        es = [e for e in ex if e.cause == c]
        n = sum(len(e.msgs) for e in es)
        out[c] = {
            "messages": n,
            "share": round(n / total, 3),
            "exchanges": len(es),
            "avg_score": round(sum(e.score for e in es) / len(es), 3) if es else 0.0,
        }
    by_trigger: dict[str, list[float]] = defaultdict(list)
    for e in ex:
        if e.cause != "audience":
            by_trigger[e.cause_trigger].append(e.score)
    out["by_trigger"] = {
        k: {"exchanges": len(v), "avg_score": round(sum(v) / len(v), 3)}
        for k, v in sorted(by_trigger.items(), key=lambda kv: -sum(kv[1]) / len(kv[1]))
    }
    return out


def _highlights(ex: list[Exchange], cast: Cast, n: int) -> list[dict[str, Any]]:
    best = sorted(ex, key=lambda e: (-e.score, e.t))
    picked: list[Exchange] = []
    for e in best:
        if len(picked) >= n:
            break
        if any(abs(p.t - e.t) < 45 for p in picked):
            continue  # spread highlights over the night, not three from the same crash
        picked.append(e)
    picked.sort(key=lambda e: e.t)
    out = []
    for e in picked:
        d = e.public(cast, quote=4)
        d["why"] = _why_it_worked(e, cast)
        out.append(d)
    return out


def _why_it_worked(e: Exchange, cast: Cast) -> str:
    bits = []
    if e.voices >= 3:
        bits.append(f"{e.voices} voices")
    elif e.voices == 2:
        bits.append("two voices")
    if e.depth >= 2:
        bits.append(f"a reply chain of {e.depth}")
    if e.cross:
        who = [
            _handle(cast, m.addressed_to) for m in e.msgs if m.addressed_to and m.addressed_to != "streamer"
        ]
        bits.append(f"they talked to each other ({', '.join(dict.fromkeys(who))})")
    names = {
        "memory": "a memory from another night",
        "stance": "a real disagreement",
        "bit": "a bit",
        "callback": "a callback",
        "joke": "a running joke",
        "spanish": "answered in Spanish",
    }
    bits += [names[t] for t in e.texture if t in names]
    if e.cause_t is not None and e.t - e.cause_t <= 6:
        bits.append("they jumped on it")
    if e.key_moment:
        bits.append(f"key moment: {e.key_moment.replace('_', ' ')}")
    return ", ".join(bits) if bits else "one line, but it landed"


def _flat_spots(data: SessionData, ex: list[Exchange], cfg: Any, cast: Cast) -> dict[str, Any]:
    window = float(cfg.bid_window_s)
    msgs = data.msgs
    speech = data.speech
    # 1. Things you said that asked for a reaction and got none.
    missed: list[dict[str, Any]] = []
    bids = [s for s in speech if s.bid]
    last_bid_t = -1e9
    for s in bids:
        if s.t - last_bid_t < 20:  # the second half of the same story is the same bid
            last_bid_t = s.t
            continue
        last_bid_t = s.t
        # Picked up = an exchange the review attributes to what you said, within the window. A crash
        # reaction that happened to land in the window is the crash's, not yours.
        got = [
            e
            for e in ex
            if e.cause == "you"
            and e.cause_t is not None
            and s.t <= e.cause_t <= s.t + 20
            and e.t <= s.t + 20 + window
        ]
        if got:
            continue
        before = sum(1 for m in msgs if s.t - 60 < m.t <= s.t)
        nxt_scene = next(
            (sc for sc in data.scenes if s.t < sc.t <= s.t + 12 and sc.kind in ("crash", "death", "wanted")),
            None,
        )
        if before >= data.pace_cap - 1:
            why, why_kind = f"the room was already at its cap ({data.pace_cap}/min at {data.activity})", "cap"
        elif nxt_scene is not None:
            why, why_kind = (
                f"{_scene_text(nxt_scene)} {int(nxt_scene.t - s.t)} s later took the room's attention",
                "cut_off",
            )
        else:
            why, why_kind = "nobody bit", "no_interest"
        missed.append(
            {
                "t": round(s.t, 1),
                "at": mmss(s.t),
                "text": s.text,
                "trigger": s.trigger,
                "why": why,
                "why_kind": why_kind,
            }
        )
    # 2. Questions you asked and then talked over.
    talked_over: list[dict[str, Any]] = []
    for i, s in enumerate(speech):
        if not s.question or i + 1 >= len(speech):
            continue
        nxt = speech[i + 1]
        answered_between = any(s.t < m.t < nxt.t for m in msgs)
        if nxt.t - s.t < 8:
            # You did not leave room for an answer, whether or not one had started to come in.
            talked_over.append(
                {
                    "t": round(s.t, 1),
                    "at": mmss(s.t),
                    "text": s.text,
                    "gap_s": round(nxt.t - s.t, 1),
                    "next": nxt.text,
                    "room_had_started": answered_between,
                }
            )
    # 3. Times the room tried to restart you after a quiet stretch (a nudge, a bit, a memory brought up
    # into silence) and you never answered. A callback quoting you back asks for nothing and is not counted.
    unanswered = []
    for e in ex:
        if e.cause != "audience":
            continue
        m = e.msgs[0]
        after_quiet = not any(m.t - 90 <= s.t < m.t for s in speech)
        if m.trigger != "silence" and m.kind != "bit" and not after_quiet:
            continue
        if m.kind == "callback" and m.trigger == "callback":
            continue
        if not any(m.t < s.t <= m.t + 60 for s in speech):
            unanswered.append(
                {
                    "t": round(m.t, 1),
                    "at": mmss(m.t),
                    "text": m.text,
                    "persona_id": m.persona_id,
                    "what": e.cause_text,
                }
            )
    away = _away(data)
    # 4. Dead air: nothing said, nothing happening, nobody talking.
    marks = sorted([*(s.t for s in speech), *(s.t for s in data.scenes), *(m.t for m in msgs)])
    dead: list[dict[str, Any]] = []
    for a, b in itertools.pairwise(marks):
        if b - a >= float(cfg.dead_air_s):
            during_away = away is not None and away["from_t"] <= a and b <= away["to_t"] + 1
            dead.append(
                {
                    "from": mmss(a),
                    "to": mmss(b),
                    "t": round(a, 1),
                    "seconds": round(b - a),
                    "away": during_away,
                }
            )
    if marks and data.duration - marks[-1] >= float(cfg.dead_air_s):
        dead.append(
            {
                "from": mmss(marks[-1]),
                "to": mmss(data.duration),
                "t": round(marks[-1], 1),
                "seconds": round(data.duration - marks[-1]),
                "away": False,
            }
        )
    # 5. The same thing three times in a row, with the room running out of voices.
    runs: list[dict[str, Any]] = []
    i = 0
    # Only game events repeat in a way the room can run dry on; you talking three times is a stream.
    non_aud = [e for e in ex if e.cause == "game" and e.cause_trigger in GAME_TRIGGERS]
    while i < len(non_aud):
        j = i
        while (
            j + 1 < len(non_aud)
            and non_aud[j + 1].cause_trigger == non_aud[i].cause_trigger
            and non_aud[j + 1].t - non_aud[j].t <= 180
        ):
            j += 1
        if j - i + 1 >= 3:
            run = non_aud[i : j + 1]
            runs.append(
                {
                    "trigger": run[0].cause_trigger,
                    "from": mmss(run[0].t),
                    "to": mmss(run[-1].t),
                    "t": round(run[0].t, 1),
                    "count": len(run),
                    "voices": [e.voices for e in run],
                    "scores": [round(e.score, 2) for e in run],
                }
            )
        i = j + 1
    # 6. Bits that never developed.
    stalled = [
        e.public(cast, 1)
        for e in ex
        if e.cause == "audience" and any(m.kind == "bit" for m in e.msgs) and len(e.msgs) == 1
    ]
    return {
        "missed_bids": missed,
        "talked_over": talked_over,
        "unanswered_nudges": unanswered,
        "away": away,
        "dead_air": dead,
        "repetition": runs,
        "stalled_bits": stalled,
        "count": len(missed)
        + len(talked_over)
        + len(unanswered)
        + len([d for d in dead if not d["away"]])
        + len(runs),
    }


def _away(data: SessionData) -> dict[str, Any] | None:
    """You said you were stepping away: how long you said, how long it was."""
    for i, s in enumerate(data.speech):
        if not AWAY_RE.search(s.text):
            continue
        nxt = next((n for n in data.speech[i + 1 :]), None)
        gone = (nxt.t if nxt else data.duration) - s.t
        if gone < 60:
            continue
        m = AWAY_MINUTES_RE.search(s.text)
        promised = None
        if m:
            w = m.group(1).lower()
            promised = (int(w) if w.isdigit() else NUM_WORDS.get(w)) or None
        nudged = sum(
            1
            for mm in data.msgs
            if mm.trigger in ("silence", "bit") and s.t < mm.t <= s.t + gone and not mm.reply_to
        )
        return {
            "t": round(s.t, 1),
            "at": mmss(s.t),
            "text": s.text,
            "from_t": s.t,
            "to_t": s.t + gone,
            "promised_min": promised,
            "gone_s": round(gone),
            "gone": mmss(gone),
            "over_by_s": round(gone - promised * 60) if promised else None,
            "nudges": nudged,
        }
    return None


def _natural(data: SessionData, ex: list[Exchange], bins: list[dict[str, Any]], cast: Cast) -> dict[str, Any]:
    total = sum(len(e.msgs) for e in ex) or 1
    conv_msgs = sum(len(e.msgs) for e in ex if e.conversational)
    takes = [e for e in ex if len(e.msgs) >= 2 and e.depth == 1 and e.cross == 0 and not e.you_answered]
    asked = [
        e
        for e in ex
        if any(
            ("?" in m.text or m.trigger == "silence") and m.addressed_to in (None, "streamer") for m in e.msgs
        )
    ]
    answered = [e for e in asked if e.you_answered]
    es_said = [s for s in data.speech if s.trigger == "spanish" or (s.lang or "") in ("es", "mix")]
    es_answered = 0
    for s in es_said:
        if any(s.t < m.t <= s.t + 25 and (m.lang or "en") != "en" for m in data.msgs):
            es_answered += 1
    # Best and worst stretch: two consecutive bins.
    best = worst = None
    for a, b in zip(bins, bins[1:] + [None], strict=False):
        msgs = a["messages"] + (b["messages"] if b else 0)
        conv = a["conversational"] + (b["conversational"] if b else 0)
        if msgs < 3:
            continue
        share = conv / msgs
        if best is None or (conv, share) > (best[0], best[1]):
            best = (conv, share, a)
        if worst is None or (share, -msgs) < (worst[0], -worst[1]) or (share == worst[0] and msgs > worst[1]):
            worst = (share, msgs, a)

    def stretch(b: dict[str, Any] | None, label: str) -> dict[str, Any] | None:
        if b is None:
            return None
        t_from, t_to = b["t"], b["t"] + 2 * (bins[1]["t"] if len(bins) > 1 else 60)
        inside = [e for e in ex if t_from <= e.t < t_to]
        quoted = (
            sorted(inside, key=lambda e: -e.score)[:2]
            if label == "best"
            else sorted(inside, key=lambda e: -len(e.msgs))[:1]
        )
        return {
            "from": mmss(t_from),
            "to": mmss(min(t_to, data.duration)),
            "t": t_from,
            "messages": sum(len(e.msgs) for e in inside),
            "conversational": sum(len(e.msgs) for e in inside if e.conversational),
            "exchanges": [e.public(cast, 4) for e in quoted],
            "summary": _stretch_summary(inside, cast, label),
        }

    return {
        "share": round(conv_msgs / total, 3),
        "conversational_messages": conv_msgs,
        "messages": total,
        "stacked_takes": len(takes),
        "asked_you": len(asked),
        "you_answered": len(answered),
        "spanish_said": len(es_said),
        "spanish_answered": es_answered,
        "best": stretch(best[2] if best else None, "best"),
        "worst": stretch(worst[2] if worst and (best is None or worst[2] is not best[2]) else None, "worst"),
        "note": "Conversation here means someone replied to someone (a chain or a line aimed at another persona) or you answered the room. Stacked takes are two or more one-liners at you with nobody picking up anybody.",
    }


def _stretch_summary(inside: list[Exchange], cast: Cast, label: str) -> str:
    if not inside:
        return "nothing happened here"
    if label == "best":
        parts = []
        for e in sorted(inside, key=lambda e: -e.score)[:2]:
            who = " and ".join(_handle(cast, p) for p in e.personas()[:3])
            how = "argued" if "stance" in e.texture else "built on each other" if e.depth >= 2 else "piled in"
            parts.append(f"{who} {how} ({e.cause_text})" + (", and you answered" if e.you_answered else ""))
        return "; ".join(parts)
    takes = [e for e in inside if len(e.msgs) >= 2 and e.depth == 1 and e.cross == 0]
    if takes:
        e = max(takes, key=lambda e: len(e.msgs))
        return f"{len(e.msgs)} one-liners at you about {e.cause_text} with nobody replying to anybody"
    return "lines came one at a time with no thread between them"


def _chemistry(data: SessionData, ex: list[Exchange], cast: Cast) -> dict[str, Any]:
    pair_replies: Counter[tuple[str, str]] = Counter()
    pair_co: Counter[tuple[str, str]] = Counter()
    pair_scores: dict[tuple[str, str], list[float]] = defaultdict(list)
    pair_topics: dict[tuple[str, str], set[str]] = defaultdict(set)
    per: dict[str, dict[str, Any]] = {}
    for p in cast:
        per[p.id] = {
            "persona_id": p.id,
            "handle": p.handle,
            "color": p.color,
            "messages": 0,
            "share": 0.0,
            "led": 0,
            "scores": [],
            "triggers": Counter(),
            "memories": 0,
            "languages": Counter(),
            "enabled": data.persona_enabled(p.id),
            "lights_up_on": [k for k, _ in sorted(p.interests.items(), key=lambda kv: -kv[1])[:3]],
        }
    total = sum(len(e.msgs) for e in ex) or 1
    for e in ex:
        ps = e.personas()
        for a in ps:
            if a not in per:
                continue
            per[a]["scores"].append(e.score)
            per[a]["triggers"][e.cause_trigger if e.cause != "audience" else "audience"] += 1
        if ps and ps[0] in per:
            per[ps[0]]["led"] += 1
        for m in e.msgs:
            if m.persona_id in per:
                per[m.persona_id]["messages"] += 1
                per[m.persona_id]["languages"][m.lang or "en"] += 1
                if m.memory_id:
                    per[m.persona_id]["memories"] += 1
            if m.addressed_to and m.addressed_to != "streamer" and m.addressed_to != m.persona_id:
                key = tuple(sorted((m.persona_id, m.addressed_to)))
                pair_replies[key] += 1
                if m.topic:
                    pair_topics[key].add(m.topic)
        for i, a in enumerate(ps):
            for b in ps[i + 1 :]:
                key = tuple(sorted((a, b)))
                pair_co[key] += 1
                pair_scores[key].append(e.score)
    pairs = []
    for key in set(pair_co) | set(pair_replies):
        sc = pair_scores.get(key, [])
        avg = sum(sc) / len(sc) if sc else 0.0
        strength = (2 * pair_replies[key] + pair_co[key]) * (0.5 + avg)
        pairs.append(
            {
                "a": key[0],
                "b": key[1],
                "a_handle": _handle(cast, key[0]),
                "b_handle": _handle(cast, key[1]),
                "replies": pair_replies[key],
                "together": pair_co[key],
                "topics": sorted(pair_topics.get(key, ())),
                "avg_score": round(avg, 2),
                "strength": round(strength, 2),
            }
        )
    pairs.sort(key=lambda p: (-p["strength"], p["a"]))
    spoke = [pid for pid, d in per.items() if d["messages"] > 0]
    never = []
    for i, a in enumerate(spoke):
        for b in spoke[i + 1 :]:
            if pair_co[tuple(sorted((a, b)))] == 0 and pair_replies[tuple(sorted((a, b)))] == 0:
                never.append({"a_handle": _handle(cast, a), "b_handle": _handle(cast, b)})
    personas = []
    for d in per.values():
        sc = d.pop("scores")
        trig = d.pop("triggers")
        langs = d.pop("languages")
        d["share"] = round(d["messages"] / total, 3)
        d["avg_score"] = round(sum(sc) / len(sc), 2) if sc else 0.0
        d["best_on"] = [k for k, _ in trig.most_common(2)]
        d["spanish_share"] = round(sum(v for k, v in langs.items() if k != "en") / max(1, d["messages"]), 2)
        d["note"] = _persona_note(d, data)
        personas.append(d)
    personas.sort(key=lambda d: -d["messages"])
    return {"pairs": pairs[:6], "never_crossed": never[:6], "personas": personas}


def _persona_note(d: dict[str, Any], data: SessionData) -> str:
    if not d["enabled"]:
        return "muted all night"
    if d["messages"] == 0:
        return "never spoke; lights up on " + ", ".join(d["lights_up_on"])
    mins = max(1.0, data.duration / 60)
    if d["messages"] / mins < 0.25:
        return f"quiet ({d['messages']} lines in {int(mins)} min); lights up on " + ", ".join(
            d["lights_up_on"]
        )
    bits = []
    if d["led"] >= 3:
        bits.append(f"led {d['led']} exchanges")
    if d["avg_score"] >= 0.45:
        bits.append("in the good ones")
    if d["memories"]:
        bits.append(f"brought back {d['memories']} memor{'y' if d['memories'] == 1 else 'ies'}")
    if d["spanish_share"] >= 0.5:
        bits.append("mostly in Spanish")
    return "; ".join(bits) if bits else f"steady ({d['messages']} lines)"


def _remembers(data: SessionData, cast: Cast) -> list[dict[str, Any]]:
    out = []
    for m in data.memories:
        d = json.loads(m.get("data") or "{}")
        out.append(
            {
                "id": m["id"],
                "kind": m["kind"],
                "text": m["text"],
                "topic": m.get("topic"),
                "owner": _handle(cast, m.get("persona_id")) if m.get("persona_id") else None,
                "count": m.get("count"),
                "kept": d.get("kept"),
            }
        )
    return out


def _count_bids(data: SessionData) -> int:
    n, last = 0, -1e9
    for s in data.speech:
        if s.bid:
            if s.t - last >= 20:
                n += 1
            last = s.t
    return n


def _scorecard(
    data: SessionData,
    ex: list[Exchange],
    drivers: dict[str, Any],
    flat: dict[str, Any],
    natural: dict[str, Any],
) -> dict[str, Any]:
    scores = [e.score for e in ex]
    weighted = sum(e.score * len(e.msgs) for e in ex) / max(1, sum(len(e.msgs) for e in ex))
    top = sorted(scores, reverse=True)[:5]
    peaks = sum(top) / len(top) if top else 0.0
    best = max(ex, key=lambda e: e.score) if ex else None
    bids_total = _count_bids(data)
    missed = len(flat["missed_bids"])
    dead_there = sum(d["seconds"] for d in flat["dead_air"] if not d["away"])
    lead = max(("you", "game", "audience"), key=lambda k: drivers[k]["share"]) if ex else "quiet"
    return {
        "entertaining": round(100 * (0.6 * weighted + 0.4 * peaks)),
        "entertaining_note": (
            "60% the average exchange score weighted by lines, 40% the average of the five best exchanges. "
            "An exchange scores on voices, reply chains, personas talking to each other, speed, texture "
            "(a memory, a bit, a clash, Spanish answered in Spanish), key moments, and loses a quarter when it is "
            "the third reaction in a row to the same thing."
        ),
        "natural": round(100 * natural["share"]),
        "best_exchange": best.score if best else 0.0,
        "lead": lead,
        "you_share": drivers["you"]["share"] if ex else 0.0,
        "game_share": drivers["game"]["share"] if ex else 0.0,
        "audience_share": drivers["audience"]["share"] if ex else 0.0,
        "bids": bids_total,
        "bids_missed": missed,
        "bids_picked_up": max(0, bids_total - missed),
        "questions_talked_over": len(flat["talked_over"]),
        "dead_air_s": int(dead_there),
        "dead_air_stretches": len([d for d in flat["dead_air"] if not d["away"]]),
        "messages": sum(len(e.msgs) for e in ex),
        "exchanges": len(ex),
        "avg_score": round(sum(scores) / len(scores), 3) if scores else 0.0,
        "verdict": _verdict(lead, drivers, natural, flat, best),
    }


def _verdict(
    lead: str, drivers: dict[str, Any], natural: dict[str, Any], flat: dict[str, Any], best: Exchange | None
) -> str:
    if best is None:
        return "Nothing to review: the room never spoke."
    who = {
        "you": "You carried the room",
        "game": "The game carried the room",
        "audience": "The audience kept itself company",
    }[lead]
    share = round(100 * drivers[lead]["share"])
    s = f"{who} ({share}% of the lines)."
    if natural["share"] >= 0.4:
        s += " It read as a conversation more often than not."
    elif natural["share"] >= 0.2:
        s += " It was mostly reactions with a few real exchanges."
    else:
        s += " It was mostly one-liners at you."
    if best.cause == "you":
        s += f" The best thing you did: {best.cause_text.removeprefix('you: ')} at {mmss(best.cause_t or best.t)}."
    elif best.cause == "game":
        s += f" The biggest moment was {best.cause_text} at {mmss(best.t)}."
    if flat["count"]:
        s += f" {flat['count']} flat spot{'s' if flat['count'] != 1 else ''} below."
    return s
