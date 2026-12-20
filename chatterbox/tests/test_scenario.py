"""M4: the ScenarioPlayer and its API."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from engine.bus import Event, EventBus
from engine.director.clock import StreamClock
from engine.inputs.scenario_player import (
    SCENARIOS_DIR,
    ScenarioError,
    ScenarioPlayer,
    list_scenarios,
    load_scenario,
)
from tests.test_api import BASE, auth_headers


def test_gta_scenario_loads_and_lists():
    sc = load_scenario(SCENARIOS_DIR / "gta_session.json")
    assert sc["id"] == "gta_session" and sc["duration_s"] >= 780
    kinds = {e["kind"] for e in sc["events"] if e["type"] == "scene"}
    assert {"crash", "death", "win", "wanted", "location", "menu", "idle"} <= kinds
    langs = {e.get("lang") for e in sc["events"] if e["type"] == "speech"}
    assert {"en", "es"} <= langs
    listed = list_scenarios()
    assert [s["id"] for s in listed] == ["gta_session", "rough_night"] and listed[0]["speech"] + listed[0][
        "scene"
    ] == len(sc["events"])


@pytest.mark.parametrize(
    "events, message",
    [
        ([{"t": 5, "type": "speech", "text": "a"}, {"t": 1, "type": "speech", "text": "b"}], "out of order"),
        ([{"t": 0, "type": "noise"}], "want speech or scene"),
        ([{"t": 0, "type": "speech", "text": "  "}], "no text"),
        ([{"t": 0, "type": "scene"}], "no kind"),
    ],
)
def test_loader_rejects_bad_scenarios(tmp_path, events, message):
    p = tmp_path / "bad.json"
    p.write_text(json.dumps({"id": "bad", "title": "bad", "events": events}))
    with pytest.raises(ScenarioError, match=message):
        load_scenario(p)


async def test_player_plays_pauses_resumes_and_stops(tmp_path):
    (tmp_path / "tiny.json").write_text(
        json.dumps(
            {
                "id": "tiny",
                "title": "tiny",
                "duration_s": 12,
                "events": [
                    {"t": 0, "type": "speech", "text": "one"},
                    {"t": 2, "type": "scene", "kind": "crash"},
                    {"t": 4, "type": "speech", "text": "three"},
                    {"t": 10, "type": "speech", "text": "four"},
                ],
            }
        )
    )
    bus, clock = EventBus(), StreamClock()
    bus.bind_loop(asyncio.get_running_loop())
    seen: list[Event] = []
    bus.subscribe("speech.final", seen.append)
    bus.subscribe("scene.event", seen.append)
    states: list[str] = []
    bus.subscribe("scenario.state", lambda ev: states.append(ev.data["state"]))
    player = ScenarioPlayer(bus, clock, tmp_path)
    info = await player.play("tiny", speed=20)
    assert info["state"] == "playing" and clock.speed == 20
    await asyncio.sleep(0.3)  # ~6 scenario seconds
    assert [e.type for e in seen] == ["speech.final", "scene.event", "speech.final"]
    assert seen[1].data["kind"] == "crash" and seen[0].source == "scenario"
    await player.pause()
    pos = player.position()
    await asyncio.sleep(0.3)
    assert player.state == "paused" and player.position() == pos and len(seen) == 3
    await player.resume()
    await player.wait()
    assert player.state == "finished" and len(seen) == 4 and clock.speed == 1.0
    assert states[0] == "playing" and "paused" in states and states[-1] == "finished"
    await player.stop()
    assert player.state == "stopped" and player.info()["position_s"] == 0
    with pytest.raises(ScenarioError):
        await player.play("nope")


def test_scenario_api(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        assert [s["id"] for s in c.get("/api/scenarios").json()] == ["gta_session", "rough_night"]
        assert c.get("/api/scenario").json()["state"] == "stopped"
        assert c.post("/api/scenario/play", json={"id": "gta_session"}).status_code in (401, 403)
        r = c.post("/api/scenario/play", json={"id": "gta_session", "speed": 20}, headers=auth_headers(c))
        assert r.status_code == 200 and r.json()["state"] == "playing" and r.json()["speed"] == 20
        assert (
            c.post("/api/scenario/play", json={"id": "missing"}, headers=auth_headers(c)).status_code == 404
        )
        assert c.post("/api/scenario/pause", headers=auth_headers(c)).json()["state"] == "paused"
        assert c.post("/api/scenario/speed", json={"speed": 5}, headers=auth_headers(c)).json()["speed"] == 5
        assert c.post("/api/scenario/resume", headers=auth_headers(c)).json()["state"] == "playing"
        assert c.get("/api/status").json()["scenario"]["state"] == "playing"
        room = c.get("/api/room").json()
        assert {"activity", "pace_cap_per_min", "busyness", "notes", "moments", "room"} <= set(room)
        assert c.post("/api/scenario/stop", headers=auth_headers(c)).json()["state"] == "stopped"
