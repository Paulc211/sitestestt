"""Consolidation: what a night leaves behind in the audience's memory.

Runs when a session ends (or on demand for an older one). A deterministic local pass reads the
session's transcript, chat, threads, scene events and moments and writes `memories`: lore, promises,
running-joke motif counts, stance-clash rounds, all-time stats; and recomputes `relationships` from
the whole history. Then one call on the `memory` role goes through the ProviderGateway with the
digest. In Phase 1 that provider is the mock: it is priced and ledgered like a real pass and returns
the digest unchanged, and nothing it returns is written as a memory. If the budget refuses the call,
the memories are already saved. Running consolidation twice for the same session changes nothing.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from engine.budget.gate import BudgetExceeded
from engine.memory.store import MemoryStore
from engine.personas.model import Cast
from engine.providers.base import ProviderError, Request
from engine.settings.config import MemorySection

log = logging.getLogger(__name__)

NUM_WORDS = {2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight"}
STORY_MARKERS = (
    "my cousin",
    "my mom",
    "my dad",
    "my brother",
    "my sister",
    "my girl",
    "my boy",
    "my boss",
    "my job",
    "last night",
    "yesterday",
    "at work",
    "so basically",
    "one time",
    "story time",
    "this one time",
)
PROMISE_PATTERNS = (
    re.compile(r"\bthe plan is(?: simple,?)?(?: to)?\s+(.+)", re.IGNORECASE),
    re.compile(r"\btonight(?: we're| we are| i'm| i am)?(?: gonna| going to)\s+(.+)", re.IGNORECASE),
    re.compile(
        r"\b(?:we're|we are|i'm|i am) (?:gonna|going to)\s+(.+?)\s+(?:tonight|today)\b", re.IGNORECASE
    ),
    re.compile(r"\bnext stream(?: we're| we are| i'm| i am)?(?: gonna| going to)?\s+(.+)", re.IGNORECASE),
    re.compile(r"\bi (?:promise|swear)(?: i'll| i will| to)?\s+(.+)", re.IGNORECASE),
)
ONE_MORE = re.compile(r"\bone more (mission|race|try|run|round|game|lap)\b", re.IGNORECASE)
CLASH_LABELS = {"skill": "the 'is he improving' debate", "cops": "the cops debate"}


def _clean_phrase(text: str, limit: int = 70) -> str:
    t = text.strip().strip(".,!?;: ").replace("  ", " ")
    if len(t) > limit:
        t = t[:limit].rsplit(" ", 1)[0].rstrip(",;: ")
    return t


def _has(text: str, keyword: str) -> bool:
    return re.search(rf"(?<![a-z0-9]){re.escape(keyword.lower())}(?![a-z0-9])", text.lower()) is not None


def topic_label(topic: str) -> str:
    if topic in CLASH_LABELS:
        return CLASH_LABELS[topic]
    return "the " + topic.replace("_", " ").title() + " debate"


@dataclass
class Digest:
    session_id: str
    night: int
    lore: list[dict[str, Any]] = field(default_factory=list)
    promises: list[dict[str, Any]] = field(default_factory=list)
    jokes: list[dict[str, Any]] = field(default_factory=list)
    clashes: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, int] = field(default_factory=dict)
    relationships: int = 0
    model_pass: dict[str, Any] = field(default_factory=dict)

    def counts(self) -> dict[str, Any]:
        return {
            "night": self.night,
            "lore": len(self.lore),
            "promises": len(self.promises),
            "jokes": len([j for j in self.jokes if j["hits_tonight"]]),
            "clashes": len(self.clashes),
            "stats": self.stats,
            "relationships": self.relationships,
            "model_pass": self.model_pass,
        }

    def text(self) -> str:
        """The digest as prose: the prompt for the memory role (and what the mock echoes back)."""
        lines = [f"Night {self.night} digest."]
        lines += [f"lore: {m['text']}" for m in self.lore]
        lines += [f"promise: {m['text']} (kept: {m['data'].get('kept')})" for m in self.promises]
        lines += [f"joke: {j['text']} x{j['count']}" for j in self.jokes if j["hits_tonight"]]
        lines += [f"clash: {c['text']} rounds={c['count']}" for c in self.clashes]
        lines.append("stats: " + ", ".join(f"{k}={v}" for k, v in self.stats.items()))
        return "\n".join(lines)


class Consolidator:
    def __init__(
        self,
        store: MemoryStore,
        cast: Cast,
        cfg: Callable[[], MemorySection],
        gateway: Any | None = None,
        gate: Any | None = None,
        nickname: Callable[[], str] = lambda: "he",
    ) -> None:
        self.store, self.cast, self._cfg, self.gateway, self.gate, self.nickname = (
            store,
            cast,
            cfg,
            gateway,
            gate,
            nickname,
        )

    @property
    def cfg(self) -> MemorySection:
        return self._cfg()

    # -- entry points --------------------------------------------------------------
    async def run(self, session_id: str) -> Digest:
        digest = self.digest(session_id)
        self.write(digest)
        if self.cfg.model_pass and self.gateway is not None:
            digest.model_pass = await self._model_pass(digest)
        else:
            digest.model_pass = {"ran": False, "reason": "model_pass disabled"}
        con = self.store.connect()
        row = con.execute("SELECT summary FROM sessions WHERE id=?", (session_id,)).fetchone()
        summary = json.loads(row["summary"]) if row and row["summary"] else {}
        summary["memory"] = digest.counts()
        con.execute(
            "UPDATE sessions SET consolidated_at=?, summary=? WHERE id=?",
            (time.time(), json.dumps(summary), session_id),
        )
        return digest

    def consolidated(self, session_id: str) -> bool:
        r = (
            self.store.connect()
            .execute("SELECT consolidated_at FROM sessions WHERE id=?", (session_id,))
            .fetchone()
        )
        return bool(r and r["consolidated_at"])

    # -- the local pass --------------------------------------------------------------
    def digest(self, session_id: str) -> Digest:
        con = self.store.connect()
        srow = con.execute("SELECT night FROM sessions WHERE id=?", (session_id,)).fetchone()
        if srow is None:
            raise KeyError(session_id)
        night = int(srow["night"] or 1)
        speech = [
            (float(r["ts"]), str(r["text"]))
            for r in con.execute(
                "SELECT ts, text FROM transcript_segments WHERE session_id=? ORDER BY ts", (session_id,)
            )
        ]
        chat = [
            dict(r)
            for r in con.execute(
                "SELECT id, ts, persona_id, text, trigger, beat_id, reply_to, addressed_to, key_moment, topic "
                "FROM chat_messages WHERE session_id=? ORDER BY id",
                (session_id,),
            )
        ]
        moments = [
            dict(r)
            for r in con.execute(
                "SELECT ts, title, kind, place, car, reaction_score, marked_by FROM moments WHERE session_id=? ORDER BY ts",
                (session_id,),
            )
        ]
        events = [
            dict(r)
            for r in con.execute(
                "SELECT ts, type, data FROM events WHERE session_id=? ORDER BY ts", (session_id,)
            )
        ]
        d = Digest(session_id, night)
        d.lore = self._lore_from_moments(moments, chat, speech, session_id, night)
        d.lore += self._lore_from_stories(speech, chat, session_id, night)
        d.promises = self._promises(speech, events, session_id, night)
        d.jokes = self._jokes(session_id, night)
        d.clashes = self._clashes(session_id, night)
        d.stats = self._stats(session_id)
        return d

    def _who_reacted(
        self, chat: list[dict[str, Any]], ts: float, kind: str | None, window: float = 60.0
    ) -> list[str]:
        who: list[str] = []
        for m in chat:
            fits = abs(float(m["ts"]) - ts) <= window and (kind is None or m["key_moment"] == kind)
            if fits and m["persona_id"] not in who:
                who.append(m["persona_id"])
        return who

    def _lore_from_moments(
        self,
        moments: list[dict[str, Any]],
        chat: list[dict[str, Any]],
        speech: list[tuple[float, str]],
        sid: str,
        night: int,
    ) -> list[dict[str, Any]]:
        out = []
        for mo in moments:
            kind, place, car = mo["kind"], mo["place"], mo["car"]
            where = f" in {place}" if place else ""
            near = " ".join(t for ts, t in speech if 0 <= mo["ts"] - ts <= 45).lower()
            if kind == "crash_streak":
                m = re.search(r"x(\d+)", mo["title"])
                n = int(m.group(1)) if m else 3
                text = (
                    f"the {NUM_WORDS.get(n, str(n))} crashes"
                    + (" on the same street" if "same street" in near else "")
                    + where
                )
            elif kind == "death":
                motif = next(
                    (
                        mt
                        for mt in self.cast.motifs
                        if mt.trigger == "death" and any(_has(near, k) for k in mt.keywords)
                    ),
                    None,
                )
                text = f"the {motif.label.removeprefix('the ')} death" if motif else f"the death{where}"
            elif kind == "wanted":
                m = re.search(r"(\d+)", mo["title"])
                text = (
                    "the helicopter chase"
                    if "helicopter" in near
                    else f"the {m.group(1) if m else 3}-star chase"
                ) + where
            elif kind == "comeback":
                text = "the comeback right after dying" + where
            elif kind == "win":
                text = "the mission finally passing" + where
            elif kind == "clip":
                title = str(mo["title"])
                text = (
                    f"the clip from {place}"
                    if title.startswith("clip at") and place
                    else f"the '{title}' clip"
                )
            else:
                continue
            out.append(
                {
                    "kind": "lore",
                    "text": text,
                    "topic": kind,
                    "participants": self._who_reacted(
                        chat, float(mo["ts"]), kind if kind != "clip" else None
                    ),
                    "origin_session": sid,
                    "night": night,
                    "strength": round(float(mo["reaction_score"] or 0.5), 3),
                    "data": {
                        "kind": kind,
                        "place": place,
                        "car": car,
                        "ts": mo["ts"],
                        "marked_by": mo["marked_by"],
                    },
                }
            )
        return out

    def _lore_from_stories(
        self, speech: list[tuple[float, str]], chat: list[dict[str, Any]], sid: str, night: int
    ) -> list[dict[str, Any]]:
        from engine.chat.service import classify  # local import: service imports memory modules

        groups: list[list[tuple[float, str]]] = []
        for ts, text in speech:
            low = text.lower()
            if classify(text)[0] != "story" and not any(mk in low for mk in STORY_MARKERS):
                continue
            if groups and ts - groups[-1][-1][0] <= 25:
                groups[-1].append((ts, text))
            else:
                groups.append([(ts, text)])
        out = []
        for g in groups:
            joined = " ".join(t for _, t in g)
            m = re.search(r"\bmy ([a-z]+(?:'s [a-z]+)?)", joined, re.IGNORECASE)
            if m:
                phrase = f"the {m.group(1).lower()} story"
            else:
                m2 = re.search(r"\babout (.+?)(?:,| and\b|$)", joined, re.IGNORECASE)
                phrase = (
                    f"the {_clean_phrase(m2.group(1), 40).lower()} story"
                    if m2
                    else f"the '{_clean_phrase(' '.join(joined.split()[:5]), 40)}' story"
                )
            out.append(
                {
                    "kind": "lore",
                    "text": phrase,
                    "topic": "story",
                    "participants": self._who_reacted(chat, g[0][0], None, window=30.0),
                    "origin_session": sid,
                    "night": night,
                    "strength": 0.5,
                    "data": {"kind": "story", "quote": _clean_phrase(g[0][1], 120), "ts": g[0][0]},
                }
            )
        return out

    def _promises(
        self, speech: list[tuple[float, str]], events: list[dict[str, Any]], sid: str, night: int
    ) -> list[dict[str, Any]]:
        wins = any(e["type"] == "win" for e in events)
        crashes = sum(1 for e in events if e["type"] == "crash")
        found: dict[str, dict[str, Any]] = {}
        for _, text in speech:
            phrase: str | None = None
            for pat in PROMISE_PATTERNS:
                m = pat.search(text)
                if m:
                    phrase = _clean_phrase(m.group(1))
                    break
            if phrase is None:
                m = ONE_MORE.search(text)
                if m:
                    phrase = f"do one more {m.group(1).lower()} and stop"
            if not phrase or len(phrase) < 6:
                continue
            key = re.sub(r"[^a-z0-9 ]", "", phrase.lower())[:40].strip()
            if key in found:
                continue
            low = phrase.lower()
            kept: bool | None = None
            if "mission" in low and "one more" not in low:
                kept = wins
            if "not crash" in low or "no crash" in low:
                kept = False if crashes else kept
            found[key] = {
                "kind": "promise",
                "text": phrase,
                "topic": key,
                "participants": [],
                "origin_session": sid,
                "night": night,
                "strength": 0.7,
                "data": {"kept": kept, "quote": text[:140]},
            }
        return list(found.values())

    def _jokes(self, sid: str, night: int) -> list[dict[str, Any]]:
        """Motif hits across every consolidated night plus this one; recomputed, so idempotent."""
        con = self.store.connect()
        rows = con.execute(
            "SELECT t.text, s.night, s.id AS sid FROM transcript_segments t JOIN sessions s ON s.id=t.session_id "
            "WHERE s.consolidated_at IS NOT NULL OR s.id=?",
            (sid,),
        ).fetchall()
        out = []
        for mt in self.cast.motifs:
            hits, tonight, nights = 0, 0, set()
            for r in rows:
                if any(_has(str(r["text"]), k) for k in mt.keywords):
                    hits += 1
                    nights.add(int(r["night"] or 0))
                    if r["sid"] == sid:
                        tonight += 1
            if hits:
                out.append(
                    {
                        "kind": "joke",
                        "text": mt.label,
                        "topic": mt.id,
                        "participants": [],
                        "origin_session": None,
                        "night": min(nights) if nights else night,
                        "count": hits,
                        "hits_tonight": tonight,
                        "strength": round(min(1.0, 0.4 + 0.1 * hits), 3),
                        "data": {"trigger": mt.trigger, "nights": sorted(nights)},
                    }
                )
        return out

    def _clashes(self, sid: str, night: int) -> list[dict[str, Any]]:
        con = self.store.connect()
        rows = con.execute(
            "SELECT c.topic, c.beat_id, c.persona_id, s.night FROM chat_messages c JOIN sessions s ON s.id=c.session_id "
            "WHERE c.trigger='stance' AND c.topic IS NOT NULL AND (s.consolidated_at IS NOT NULL OR s.id=?)",
            (sid,),
        ).fetchall()
        # A round is a beat where two voices actually disagreed; one persona stating an opinion alone is not a clash.
        beats: dict[tuple[str, str], dict[str, Any]] = {}
        for r in rows:
            b = beats.setdefault(
                (str(r["topic"]), str(r["beat_id"])), {"who": [], "night": int(r["night"] or 0)}
            )
            if r["persona_id"] not in b["who"]:
                b["who"].append(r["persona_id"])
        by_topic: dict[str, dict[str, Any]] = {}
        for (topic, beat_id), b in beats.items():
            if len(b["who"]) < 2:
                continue
            t = by_topic.setdefault(topic, {"beats": set(), "who": [], "nights": set()})
            t["beats"].add(beat_id)
            t["nights"].add(b["night"])
            for w in b["who"]:
                if w not in t["who"]:
                    t["who"].append(w)
        out = []
        for topic, t in by_topic.items():
            out.append(
                {
                    "kind": "stance_clash",
                    "text": topic_label(topic),
                    "topic": topic,
                    "participants": t["who"],
                    "origin_session": None,
                    "night": min(t["nights"]) if t["nights"] else night,
                    "count": len(t["beats"]),
                    "strength": round(min(1.0, 0.55 + 0.05 * len(t["beats"])), 3),
                    "data": {"kind": "clash", "nights": sorted(t["nights"])},
                }
            )
        return out

    def _stats(self, sid: str) -> dict[str, int]:
        con = self.store.connect()
        out: dict[str, int] = {}
        for name, typ in (("crashes", "crash"), ("deaths", "death"), ("wins", "win")):
            n = con.execute(
                "SELECT COUNT(*) FROM events e JOIN sessions s ON s.id=e.session_id "
                "WHERE e.type=? AND (s.consolidated_at IS NOT NULL OR s.id=?)",
                (typ, sid),
            ).fetchone()[0]
            out[name] = int(n)
        return out

    # -- writing -----------------------------------------------------------------------
    def write(self, d: Digest) -> None:
        con = self.store.connect()
        now = time.time()
        sid = d.session_id
        # Lore of this session: rewrite, keeping anything the user has forgotten forgotten.
        forgotten = {
            (r["kind"], r["text"])
            for r in con.execute(
                "SELECT kind, text FROM memories WHERE origin_session=? AND forgotten=1", (sid,)
            )
        }
        con.execute("DELETE FROM memories WHERE origin_session=? AND forgotten=0 AND kind='lore'", (sid,))
        # A repeat of an earlier night's lore (same episode, same place) deepens that memory instead of
        # duplicating it: "the comeback in Vinewood" becomes a thing that keeps happening.
        for m in d.lore:
            if (m["kind"], m["text"]) in forgotten:
                continue
            row = con.execute(
                "SELECT id, data, night FROM memories WHERE kind='lore' AND text=? AND origin_session<>? ORDER BY id LIMIT 1",
                (m["text"], sid),
            ).fetchone()
            if row is None:
                self._insert(con, m, now)
                continue
            data = json.loads(row["data"]) if row["data"] else {}
            nights = sorted({*data.get("nights", [int(row["night"] or 0)]), d.night})
            if nights != data.get("nights"):
                data["nights"] = nights
                con.execute(
                    "UPDATE memories SET count=?, night=?, strength=MIN(1.0, strength+0.1), data=?, updated_at=? WHERE id=?",
                    (len(nights), d.night, json.dumps(data), now, row["id"]),
                )
        # Promises: one row per promise key across nights; a repeat raises the count once per session.
        for m in d.promises:
            row = con.execute(
                "SELECT id, data, forgotten FROM memories WHERE kind='promise' AND topic=?", (m["topic"],)
            ).fetchone()
            if row is None:
                self._insert(con, m, now)
                continue
            data = json.loads(row["data"]) if row["data"] else {}
            sessions = data.get("sessions", [row and data.get("origin") or None])
            sessions = [s for s in sessions if s]
            if sid not in sessions:
                sessions.append(sid)
                data.update({"sessions": sessions, "kept": m["data"].get("kept")})
                con.execute(  # said again tonight: the memory is now about the latest night
                    "UPDATE memories SET count=?, night=?, data=?, updated_at=? WHERE id=?",
                    (len(sessions), d.night, json.dumps(data), now, row["id"]),
                )
        # Jokes, clashes, stats: recomputed values, upsert by (kind, topic).
        for m in d.jokes + d.clashes:
            self._upsert_by_topic(con, m, now)
        for name, value in d.stats.items():
            self._upsert_by_topic(
                con,
                {
                    "kind": "stat",
                    "text": f"{name} all-time",
                    "topic": name,
                    "participants": [],
                    "origin_session": None,
                    "night": d.night,
                    "count": value,
                    "strength": 0.3,
                    "data": {},
                },
                now,
            )
        d.relationships = self._relationships(con, sid, now)

    def _insert(self, con: Any, m: dict[str, Any], now: float) -> None:
        con.execute(
            "INSERT INTO memories (kind, text, topic, persona_id, participants, origin_session, night, created_at, "
            "updated_at, count, strength, data) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                m["kind"],
                m["text"],
                m.get("topic"),
                m.get("persona_id"),
                json.dumps(m.get("participants") or []),
                m.get("origin_session"),
                m.get("night"),
                now,
                now,
                int(m.get("count", 1)),
                float(m.get("strength", 0.5)),
                json.dumps(m.get("data") or {}),
            ),
        )

    def _upsert_by_topic(self, con: Any, m: dict[str, Any], now: float) -> None:
        row = con.execute(
            "SELECT id FROM memories WHERE kind=? AND topic=?", (m["kind"], m["topic"])
        ).fetchone()
        if row is None:
            self._insert(con, m, now)
        else:
            con.execute(
                "UPDATE memories SET text=?, participants=?, count=?, strength=?, data=?, updated_at=? WHERE id=?",
                (
                    m["text"],
                    json.dumps(m.get("participants") or []),
                    int(m.get("count", 1)),
                    float(m.get("strength", 0.5)),
                    json.dumps(m.get("data") or {}),
                    now,
                    row["id"],
                ),
            )

    def _relationships(self, con: Any, sid: str, now: float) -> int:
        """Recompute every relationship from the whole chat history (consolidated nights + this one)."""
        rows = con.execute(
            "SELECT c.session_id, c.persona_id, c.addressed_to, c.reply_to FROM chat_messages c JOIN sessions s ON s.id=c.session_id "
            "WHERE s.consolidated_at IS NOT NULL OR s.id=?",
            (sid,),
        ).fetchall()
        by_id = {
            int(r["id"]): str(r["persona_id"])
            for r in con.execute(
                "SELECT c.id, c.persona_id FROM chat_messages c JOIN sessions s ON s.id=c.session_id "
                "WHERE s.consolidated_at IS NOT NULL OR s.id=?",
                (sid,),
            )
        }
        spoke: dict[str, set[str]] = {}  # persona -> sessions in which they spoke
        inter: dict[tuple[str, str], int] = {}
        for r in rows:
            a = str(r["persona_id"])
            spoke.setdefault(a, set()).add(str(r["session_id"]))
            target = r["addressed_to"]
            if (not target or target == "streamer") and r["reply_to"] is not None:
                target = by_id.get(int(r["reply_to"]))
            if not target or target == "streamer":
                inter[(a, "streamer")] = inter.get((a, "streamer"), 0) + 1
            elif target != a:
                inter[(a, str(target))] = inter.get((a, str(target)), 0) + 1
        n = 0
        for p in self.cast:
            seeds = {r.to: r for r in p.relationships}
            targets = set(seeds) | {b for (a, b) in inter if a == p.id}
            for b in targets:
                seed = seeds.get(b)
                dynamic = seed.kind if seed else "talks to"
                note = seed.note if seed else None
                interactions = inter.get((p.id, b), 0)
                if b == "streamer":
                    shared = len(spoke.get(p.id, set()))
                    strength = min(1.0, 0.3 + 0.1 * shared)
                else:
                    shared = len(spoke.get(p.id, set()) & spoke.get(b, set()))
                    strength = min(1.0, 0.25 + 0.12 * shared + 0.01 * interactions)
                con.execute(
                    "INSERT INTO relationships (a, b, dynamic, strength, updated_at, note, interactions, shared_nights, last_session) "
                    "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(a, b, dynamic) DO UPDATE SET strength=excluded.strength, "
                    "updated_at=excluded.updated_at, note=COALESCE(excluded.note, relationships.note), "
                    "interactions=excluded.interactions, shared_nights=excluded.shared_nights, last_session=excluded.last_session",
                    (p.id, b, dynamic, round(strength, 3), now, note, interactions, shared, sid),
                )
                n += 1
        return n

    # -- the model pass (mock in Phase 1) --------------------------------------------------
    async def _model_pass(self, d: Digest) -> dict[str, Any]:
        text = d.text()
        try:
            resp = await self.gateway.call(
                Request(
                    role="memory",
                    prompt=text,
                    system=(
                        "You consolidate one livestream night into audience memory: lore, promises, running jokes, "
                        "disagreements, relationships. Keep only what a regular would bring up later."
                    ),
                    max_output_tokens=400,
                    options={"mock_text": text, "session": d.session_id},
                ),
                d.session_id,
            )
        except BudgetExceeded as e:
            return {
                "ran": False,
                "reason": f"budget: {e.scope}",
                "note": "local memories saved; model pass skipped",
            }
        except ProviderError as e:
            return {"ran": False, "reason": f"provider: {type(e).__name__}", "note": "local memories saved"}
        usd = self.gateway.pricing.get(resp.model).cost(resp.usage)
        mock = resp.provider in ("mock", "local")
        return {
            "ran": True,
            "provider": resp.provider,
            "model": resp.model,
            "usd": round(usd, 6),
            "mock": mock,
            "note": "mock: digest echoed back, nothing written from it"
            if mock
            else "model output not applied (Phase 2)",
        }
