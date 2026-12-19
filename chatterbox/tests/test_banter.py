"""BanterEngine: trigger choice, slots, cooldowns, heat, language mix, callbacks, bits, jokes."""

import random

import pytest

from engine.director.antirepeat import AntiRepeat
from engine.memory.store import MemoryStore
from engine.personas.banter import BanterEngine, Context
from engine.personas.model import PERSONAS_DIR, load_cast


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


@pytest.fixture
def eng():
    clock = Clock()
    cast = load_cast(PERSONAS_DIR)
    return BanterEngine(cast, AntiRepeat(clock=clock), random.Random(7), clock), clock


def test_pick_matches_trigger_and_fills_slots(eng):
    engine, _ = eng
    tony = engine.cast.get("ghost_of_tony")
    pick = engine.pick(tony, "crash", Context(crashes=4, car="Sultan"))
    assert pick and pick.trigger == "crash" and "{" not in pick.text
    # Lines with slots the context cannot fill are skipped, never emitted half-filled.
    for _ in range(60):
        p = engine.pick(tony, "callback", Context(), fallback_triggers=())
        assert p is None or "{" not in p.text
    p = engine.pick(tony, "callback", Context(said="I'm cracked"), fallback_triggers=())
    assert p and "I'm cracked" in p.text


def test_cooldown_prevents_reuse_until_it_expires(eng):
    engine, clock = eng
    ray = engine.cast.get("quiet_ray")
    first = engine.pick(ray, "greeting", Context(), fallback_triggers=())
    seen = {first.text}
    for _ in range(20):
        p = engine.pick(ray, "greeting", Context(), fallback_triggers=())
        if p is None:
            break
        assert p.text not in seen
        seen.add(p.text)
    assert (
        engine.pick(ray, "greeting", Context(), fallback_triggers=()) is None
    )  # bank exhausted within cooldown
    clock.advance(46 * 60)
    assert engine.pick(ray, "greeting", Context(), fallback_triggers=()) is not None


def test_roast_heat_respects_roast_level(eng):
    engine, _ = eng
    tony = engine.cast.get("ghost_of_tony")
    assert engine.pick(tony, "roast", Context(name="Paul"), roast_level=0, fallback_triggers=()) is None
    mild = engine.pick(tony, "roast", Context(name="Paul"), roast_level=50, fallback_triggers=())
    assert mild and mild.heat <= 50
    hot = [
        engine.pick(tony, "roast", Context(name="Paul"), roast_level=100, fallback_triggers=())
        for _ in range(12)
    ]
    assert any(p and p.heat > 50 for p in hot)


def test_language_mix_slider(eng):
    engine, _ = eng
    chuy = engine.cast.get("chuy_505")
    picks = [
        engine.pick(chuy, "crash", Context(crashes=2, car="Elegy"), language_mix=0, fallback_triggers=())
        for _ in range(10)
    ]
    assert all(p is None or p.lang == "en" for p in picks)  # 0 = English only, even for Chuy
    picks = [
        engine.pick(chuy, "crash", Context(crashes=2, car="Elegy"), language_mix=100, fallback_triggers=())
        for _ in range(10)
    ]
    assert all(p and p.lang in ("es", "mix") for p in picks)
    tony = engine.cast.get("ghost_of_tony")
    assert BanterEngine.spanish_probability(tony, 100) == 0.0  # Tony never switches
    assert BanterEngine.spanish_probability(chuy, 50) == pytest.approx(0.65)


def test_sample_does_not_consume_cooldowns(eng):
    engine, _ = eng
    dee = engine.cast.get("dee_dee")
    lines = engine.sample(dee, "win", 5)
    assert len(lines) == 5 and all("{" not in ln for ln in lines)
    assert engine.antirepeat.line_available(f"dee_dee:win:{lines[0]}")


def test_callbacks_fire_when_due(eng):
    engine, clock = eng
    ray = engine.cast.get("quiet_ray")
    cb = engine.schedule_callback(ray, Context(said="trust me on this one"), delay_s=90)
    assert cb and engine.due_callbacks() == []
    clock.advance(91)
    due = engine.due_callbacks()
    assert len(due) == 1 and due[0].kind == "callback" and "trust me on this one" in due[0].text
    assert engine.due_callbacks() == []
    assert engine.schedule_callback(ray, Context(said=None)) is None


def test_bits_need_all_participants_and_respect_cooldown(eng):
    engine, clock = eng
    bit = engine.start_bit("silence")
    assert bit and len(bit) >= 2 and bit[0][0] > 0 and bit[-1][0] > bit[0][0]
    ids = {pick.persona_id for _, pick in bit}
    assert len(ids) >= 2
    used = set(engine.bit_last_used)
    for _ in range(10):
        more = engine.start_bit("silence")
        if more is None:
            break
    assert engine.start_bit("silence") is None  # all bits on cooldown
    clock.advance(5 * 3600)
    assert engine.start_bit("silence") is not None
    # Mute one participant of every bit: nothing eligible.
    for p in engine.cast:
        p.enabled = p.id == "ghost_of_tony"
    clock.advance(5 * 3600)
    assert engine.start_bit("silence") is None
    assert used


def test_running_jokes_from_memory(eng, tmp_path):
    engine, clock = eng
    store = MemoryStore(tmp_path / "j.db")
    nessa = engine.cast.get("nessa_og")
    assert engine.joke(nessa, "crash", store) is None
    BanterEngine.remember_joke(store, "crash", "the driveway incident, part two", "s1")
    j = engine.joke(nessa, "crash", store)
    assert j and j.kind == "joke" and "driveway" in j.text
    assert engine.joke(nessa, "crash", store) is None  # used in the last 20 minutes
    clock.advance(21 * 60)
    assert engine.joke(nessa, "crash", store) is None  # still inside the 30-minute anti-repeat window
    clock.advance(10 * 60)
    assert engine.joke(nessa, "crash", store) is not None
    row = store.connect().execute("SELECT times_used FROM jokes").fetchone()
    assert row["times_used"] == 2
