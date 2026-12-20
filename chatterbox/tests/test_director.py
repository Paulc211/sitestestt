"""M4: Director pacing, restraint, key moments, silence policy, live sliders, threads."""

from __future__ import annotations

import itertools

import pytest

from engine.director.clock import StreamClock
from engine.director.director import Stimulus
from engine.director.keymoments import KeyMomentDetector
from engine.director.room import RoomMessage, RoomState
from tests.sim import Sim

LEVELS = ("low", "medium", "high")


# -- building blocks ---------------------------------------------------------
async def test_stream_clock_runs_faster_and_can_be_frozen():
    c = StreamClock()
    c.freeze(100.0)
    assert c.now() == 100.0
    c.advance(5)
    assert c.now() == 105.0
    c.thaw()
    c.set_speed(20)
    before = c.now()
    await c.sleep(2.0)  # two stream seconds = 0.1 real seconds
    assert 1.9 <= c.now() - before <= 3.5
    c.set_speed(1.0)
    assert c.speed == 1.0


def test_room_heat_decays_and_windows_count():
    t = [0.0]
    room = RoomState(lambda: t[0])
    room.reset()
    room.bump_heat(1.0)
    assert room.heat == pytest.approx(1.0)
    t[0] = 90
    assert room.heat == pytest.approx(0.5, abs=0.01)
    for i in range(5):
        room.record(
            RoomMessage(i, 100 + i * 10, "dee_dee", "x", "speech", "b1", addressed_to="ghost_of_tony")
        )
    t[0] = 150
    assert room.msgs_last(60) == 5
    t[0] = 200
    assert room.msgs_last(60) == 1
    assert room.personas["dee_dee"].messages == 5 and room.personas["dee_dee"].last_message_id == 4
    assert room.personas["ghost_of_tony"].addressed_by == {"dee_dee": 5}


def test_key_moments_streaks_comebacks_and_cooldown():
    t = [0.0]
    room = RoomState(lambda: t[0])
    room.reset()
    det = KeyMomentDetector(lambda: t[0])
    for i in range(3):
        t[0] = i * 30
        room.crash_ts.append(t[0])
        km = det.observe("crash", room)
    assert km and km.kind == "crash_streak" and "x3" in km.title
    t[0] = 70
    room.crash_ts.append(70)
    assert det.observe("crash", room) is None  # cooldown
    t[0] = 200
    assert det.observe("death", room).kind == "death"
    t[0] = 250
    assert det.observe("win", room).kind == "comeback"
    t[0] = 1000
    assert det.observe("win", room).kind == "win"
    assert det.observe("cop", room, {"level": 2}) is None
    assert det.observe("cop", room, {"level": 3}).kind == "wanted"


# -- pacing over the scenario -------------------------------------------------
@pytest.mark.parametrize("level", LEVELS)
async def test_pace_cap_holds_at_every_level(config_path, level):
    sim = Sim(config_path, activity=level)
    await sim.start()
    await sim.play()
    cap = sim.engine.chat.director.pace_cap()
    assert sim.messages, "the room said nothing"
    assert sim.max_per_minute() <= cap, f"{level}: {sim.max_per_minute()} msgs in a minute, cap {cap}"
    k = {"low": 1, "medium": 2, "high": 3}[level]
    # Exchanges by design have more voices: scripted bits, the once-a-night opening, stance clashes (M6).
    for beat_id, msgs in sim.by_beat().items():
        if all(m["key_moment"] is None and m["kind"] not in ("bit", "opening", "stance") for m in msgs):
            assert len(msgs) <= k, f"{level}: beat {beat_id} had {len(msgs)} speakers"
    sim.close()


async def test_more_activity_means_more_chat(config_path):
    totals = {}
    for level in LEVELS:
        sim = Sim(config_path, activity=level)
        await sim.start()
        await sim.play()
        totals[level] = len(sim.messages)
        sim.close()
    assert totals["low"] < totals["medium"] <= totals["high"] * 1.05, totals


async def test_medium_shows_restraint(config_path):
    """At medium at least 30% of what happens gets no reaction at all: an audience, not a laugh track."""
    sim = Sim(config_path, activity="medium")
    await sim.start()
    await sim.play()
    room = sim.engine.chat.room
    assert room.stimuli >= 40
    frac = room.zero_message_stimuli / room.stimuli
    assert frac >= 0.30, f"only {frac:.0%} of stimuli went unanswered"
    sim.close()


async def test_silence_nudge_cooldown_is_honoured(config_path):
    sim = Sim(config_path, activity="high", silence_nudge_minutes=4)
    await sim.start()
    await sim.emit({"type": "speech", "text": "ok going quiet for a bit"})
    await sim.step_to(20 * 60, tick_every=5.0)  # twenty minutes of nothing from the streamer
    quiet = [m for m in sim.messages if m["trigger"] in ("silence", "bit")]
    beats = sorted({(m["beat_id"], m["stream_ts"]) for m in quiet}, key=lambda x: x[1])
    starts = [t for _, t in beats]
    assert 1 <= len(starts) <= 5
    gaps = [b - a for a, b in itertools.pairwise(starts)]
    assert all(g >= 4 * 60 - 1 for g in gaps), gaps
    sim.close()


async def test_key_moment_is_recorded_and_promoted(config_path):
    sim = Sim(config_path, activity="low")
    await sim.start()
    await sim.emit({"type": "scene", "kind": "death"})
    km = [m for m in sim.messages if m["key_moment"] == "death"]
    assert km, "nobody reacted to the death"
    rows = (
        sim.engine.store.connect().execute("SELECT title, marked_by, reaction_score FROM moments").fetchall()
    )
    assert [tuple(r) for r in rows] == [("wasted", "director", 0.8)]
    assert any("key moment" in n["text"] for n in sim.notes)
    # a key moment may add one voice beyond the level's cap, never more
    assert len(sim.by_beat()[km[0]["beat_id"]]) <= 2
    sim.close()


async def test_sliders_change_behaviour_live(config_path):
    sim = Sim(config_path, activity="high", roast_level=100, language_mix=100)
    await sim.start()
    await sim.play(until=140)
    before = list(sim.messages)
    assert any(m["lang"] != "en" for m in before)
    # Roast off, Spanish off, one speaker at a time: no restart.
    sim.engine.config_mgr.update(
        {"director": {"roast_level": 0, "language_mix": 0, "activity": "low"}}, persist=False
    )
    sim.messages.clear()
    await sim.play(until=400)
    after = [m for m in sim.messages if m["kind"] == "bank"]
    assert after, "nothing said after the slider change"
    assert all(m["heat"] == 0 for m in after)
    assert all(m["lang"] == "en" for m in after)
    plain = [
        v
        for v in sim.by_beat().values()
        if all(m["key_moment"] is None and m["kind"] not in ("bit", "opening", "stance") for m in v)
    ]
    assert all(len(v) <= 1 for v in plain)
    sim.close()


# -- threads: the shape future viewer-to-viewer conversation needs -------------
async def test_bits_are_threaded_with_reply_to_and_addressed_to(config_path):
    sim = Sim(config_path, activity="high", silence_nudge_minutes=1)
    await sim.start()
    d = sim.engine.chat.director
    d.rng.random = lambda: 0.0  # the 35% bit branch always wins
    await sim.step_to(5 * 60, tick_every=5.0)
    bits = [m for m in sim.messages if m["kind"] == "bit"]
    assert len(bits) >= 3
    first, rest = bits[0], bits[1:]
    assert first["reply_to"] is None and first["addressed_to"] is None
    prev = first
    for m in rest:
        if m["beat_id"] != prev["beat_id"]:
            prev = m
            continue
        assert m["reply_to"] == prev["id"] and m["addressed_to"] == prev["persona_id"]
        prev = m
    rows = (
        sim.engine.store.connect()
        .execute("SELECT id, reply_to, addressed_to FROM chat_messages WHERE reply_to IS NOT NULL")
        .fetchall()
    )
    assert rows
    room = sim.engine.chat.room
    assert any(ps.addressed_by for ps in room.personas.values())
    sim.close()


async def test_persona_message_is_a_stimulus_with_listen_only_policy(config_path):
    sim = Sim(config_path)
    await sim.start()
    d = sim.engine.chat.director
    m = RoomMessage(1, sim.clock.now(), "ghost_of_tony", "he's a fan", "speech", "b1")
    assert d.observe_chat(m) is None
    assert d.plan(Stimulus("chat", "speech", "x", source_message_id=1)) is None
    sim.close()


# -- scene events: scripted stand-ins for vision --------------------------------
async def test_scene_events_react_and_do_not_double_count_with_speech(config_path):
    sim = Sim(config_path, activity="low")
    await sim.start()
    await sim.emit({"type": "scene", "kind": "crash"})
    assert sim.messages and sim.messages[-1]["trigger"] == "crash"
    await sim.step_to(2)
    await sim.emit({"type": "speech", "text": "NO WAY the pole came out of nowhere"})
    assert sim.engine.chat.room.crashes == 1  # same incident, seen then talked about
    n = len(sim.messages)
    await sim.emit({"type": "scene", "kind": "idle"})
    await sim.emit({"type": "scene", "kind": "wanted", "level": 0})
    assert len(sim.messages) == n and sim.engine.chat.room.scene == "wanted"
    await sim.emit({"type": "scene", "kind": "location", "place": "Paleto Bay"})
    assert sim.engine.chat.room.place == "Paleto Bay"
    sim.close()


async def test_tick_interval_adapts_to_activity_and_speed(config_path):
    sim = Sim(config_path)
    await sim.start()
    chat = sim.engine.chat
    assert chat.tick_interval() == 1.0  # the streamer just "spoke" (session start)
    sim.clock.advance(120)
    assert chat.tick_interval() == 6.0
    sim.clock.thaw()
    sim.clock.set_speed(20)
    assert chat.tick_interval() == pytest.approx(0.3)
    sim.clock.set_speed(1.0)
    sim.close()
