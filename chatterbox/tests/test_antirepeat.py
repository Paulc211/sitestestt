"""Anti-repetition holds over a two-hour simulated session with the full cast."""

import random

from engine.director.antirepeat import AntiRepeat, similarity
from engine.personas.banter import BanterEngine, Context
from engine.personas.model import PERSONAS_DIR, load_cast
from tests.test_banter import Clock

TRIGGERS = (
    ["speech"] * 8
    + ["crash"] * 3
    + ["question"] * 2
    + ["win"] * 2
    + ["death", "cop", "driving", "fail", "menu", "silence", "story", "hype", "spanish"]
)


def test_similarity():
    assert (
        similarity("ok so the wall was there the whole time", "ok so the wall was there the whole time")
        == 1.0
    )
    assert similarity("ok so the wall was there the whole time", "the car did nothing wrong") == 0.0
    assert (
        0.3 < similarity("the wall was there the whole time ok", "ok the wall was there the whole time") < 1.0
    )


def test_two_hour_run_never_repeats_itself():
    clock = Clock()
    rng = random.Random(42)
    engine = BanterEngine(load_cast(PERSONAS_DIR), AntiRepeat(clock=clock), rng, clock)
    said: list[tuple[float, str, str]] = []
    asked = 0
    for _ in range(720):  # one event every 10 s for two hours
        clock.advance(10)
        trigger = rng.choice(TRIGGERS)
        ctx = Context(
            name="Paul",
            car=rng.choice(["Sultan", "Elegy", None]),
            place=rng.choice(["Vinewood", None]),
            crashes=rng.randint(0, 9),
            said=rng.choice(["trust me", "easy", "I got this", None]),
            minutes=rng.randint(1, 9),
        )
        for p in engine.cast:
            if rng.random() > p.activity * 0.5:
                continue
            asked += 1
            pick = engine.pick(p, trigger, ctx, roast_level=70, language_mix=40)
            if pick:
                said.append((clock(), p.id, pick.text))
    assert len(said) > 600, "the cast went quiet"
    miss_rate = engine.misses / asked
    assert miss_rate < 0.15, f"too many dry picks: {miss_rate:.0%}"
    # No persona says the same thing twice within 30 minutes; nothing near-identical cast-wide in that window.
    for i, (t, who, text) in enumerate(said):
        for t2, who2, text2 in said[i + 1 :]:
            if t2 - t > 30 * 60:
                break
            assert not (who == who2 and text == text2), f"{who} repeated {text!r} within 30 min"
            assert similarity(text, text2) <= 0.5, f"near-duplicate within 30 min: {text!r} / {text2!r}"
    # Every persona took part and both languages appeared.
    assert {w for _, w, _ in said} == set(engine.cast.personas)
    assert any("compa" in tx or "mijo" in tx for _, _, tx in said)
