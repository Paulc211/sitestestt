"""Persona chat through the engine: classification, speakers, mute, persistence, silence policy, cast API."""

import pytest
from fastapi.testclient import TestClient

from engine.chat.service import classify
from tests.conftest import BASE, auth_headers, collect_until, patch_config, ws_connect


@pytest.mark.parametrize(
    "text, trigger",
    [
        ("the plan is to finish the mission and not crash", "speech"),  # negated trigger words do not fire
        ("don't worry I won't hit the wall", "speech"),
        ("I crashed into the wall again", "crash"),
        ("bro I'm dead, wasted", "death"),
        ("LETS GO first try", "win"),
        ("the cops are on me, three stars", "cop"),
        ("no mames otra vez la policía", "spanish"),
        ("should I take the Sultan or the Elegy?", "question"),
        ("so basically one time my cousin", "story"),
        ("heading to Vinewood in the Elegy", "driving"),
        ("ok let me check the garage real quick", "menu"),
        ("alright chat what's good", "speech"),
    ],
)
def test_classify(text, trigger):
    t, extra = classify(text)
    assert t == trigger
    if "Elegy" in text and "Sultan" not in text:
        assert extra["car"] == "Elegy"
    if "Vinewood" in text:
        assert extra["place"] == "Vinewood"


@pytest.fixture
def fast(config_path):
    patch_config(config_path, {"director": {"time_scale": 0.0, "activity": "high"}})
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        yield c


def test_crash_gets_in_voice_reactions_with_persona_fields(fast):
    c = fast
    with ws_connect(c) as ws:
        ws.send_json({"type": "say", "text": "I crashed the Sultan into the wall at Vinewood"})
        evs = collect_until(ws, "chat.message")
        msg = evs[-1]["data"]
        assert msg["trigger"] == "crash" and msg["persona_id"] in c.app.state.engine.cast.personas
        assert msg["color"].startswith("#") and msg["handle"] and msg["lang"] in ("en", "es", "mix")
        assert msg["source"] in ("banter", "llm:mock") and "{" not in msg["text"]
    rows = c.get("/api/chat").json()
    assert rows and rows[-1]["trigger"] == "crash" and rows[-1]["handle"]
    st = c.get("/api/status").json()
    assert st["ledger_rows"] >= 1  # the budgeted path was used for the reply


def test_muted_persona_never_speaks_and_mute_persists(fast, config_path):
    c = fast
    r = c.put("/api/cast/ghost_of_tony", json={"enabled": False, "activity": 0.3}, headers=auth_headers(c))
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert c.put("/api/cast/ghost_of_tony", json={"enabled": True}).status_code == 401  # token required
    assert c.put("/api/cast/nobody", json={"enabled": True}, headers=auth_headers(c)).status_code == 404
    speakers = set()
    with ws_connect(c) as ws:
        for i in range(12):
            ws.send_json({"type": "say", "text": f"crashed into the wall again {i}"})
            for ev in collect_until(ws, "chat.message"):
                if ev["type"] == "chat.message":
                    speakers.add(ev["data"]["persona_id"])
    assert "ghost_of_tony" not in speakers and len(speakers) >= 2
    assert (
        "ghost_of_tony: {enabled: false" in config_path.read_text()
        or "enabled: false" in config_path.read_text()
    )
    # The override survives a restart; the voice bible on disk is untouched.
    from engine.app import create_app
    from engine.personas.model import PERSONAS_DIR, load_cast

    with TestClient(create_app(config_path), base_url=BASE) as c2:
        assert c2.get("/api/cast/ghost_of_tony").json()["enabled"] is False
    assert load_cast(PERSONAS_DIR).get("ghost_of_tony").enabled is True


def test_spanish_input_brings_spanish_speakers(fast):
    c = fast
    langs, who = [], []
    with ws_connect(c) as ws:
        for i in range(8):
            ws.send_json({"type": "say", "text": f"no mames compa otra vez la policía {i}"})
            for ev in collect_until(ws, "chat.message"):
                if ev["type"] == "chat.message":
                    langs.append(ev["data"]["lang"])
                    who.append(ev["data"]["persona_id"])
    assert "chuy_505" in who and any(lang in ("es", "mix") for lang in langs)


def test_cast_endpoints(fast):
    c = fast
    cast = c.get("/api/cast").json()
    assert len(cast) == 6 and all(p["bank_size"] >= 150 for p in cast) and "bank" not in cast[0]
    one = c.get("/api/cast/chuy_505?bank=1").json()
    assert one["bank"] and one["identity"] and one["voice"]["language_mix"] == 65 and one["examples"]
    s = c.get("/api/cast/gta_nerd_marcus/sample?trigger=crash&n=4").json()
    assert len(s["lines"]) == 4 and all("{" not in ln for ln in s["lines"])
    assert c.get("/api/cast/gta_nerd_marcus/sample?trigger=nope").status_code == 422
    assert "crash" in c.get("/api/cast/triggers").json()
    assert c.get("/api/cast/nobody").status_code == 404


async def test_silence_policy_and_callbacks(config_path, monkeypatch):
    """Drive the tick loop with a fake clock: a nudge or a bit after the quiet period, callbacks when due."""
    from engine.app import create_app

    patch_config(config_path, {"director": {"time_scale": 0.0, "silence_nudge_minutes": 1}})
    app = create_app(config_path)
    engine = app.state.engine
    clock = engine.clock  # one StreamClock drives chat, Director, room, banter and anti-repeat
    clock.freeze(1_000_000.0)
    seen = []
    engine.bus.subscribe("chat.message", lambda ev: seen.append(ev.data))
    import asyncio

    engine.bus.bind_loop(asyncio.get_running_loop())
    engine.sessions.start()
    engine.chat.room.streamer_last_speech_ts = clock.now()
    await engine.chat.tick()
    assert seen == []
    clock.advance(61)
    await engine.chat.tick()
    assert seen and all(m["trigger"] in ("silence", "bit") for m in seen)
    n = len(seen)
    await engine.chat.tick()  # within the nudge cooldown: nothing more
    assert len(seen) == n
    # A callback scheduled off something the streamer said fires when due.
    engine.chat.room.last_said = "I never crash on this corner"
    ray = engine.cast.get("quiet_ray")
    engine.chat.banter.schedule_callback(ray, engine.chat.context(), delay_s=30)
    clock.advance(31)
    await engine.chat.tick()
    assert seen[-1]["trigger"] == "callback" and "never crash on this corner" in seen[-1]["text"]
    engine.store.close()
