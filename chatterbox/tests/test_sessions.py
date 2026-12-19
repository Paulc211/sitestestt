"""M5: session lifecycle, persistence across restarts, clips and the mock OBS client."""

from __future__ import annotations

import time

from fastapi.testclient import TestClient

from tests.conftest import BASE, auth_headers, patch_config, recv_until, ws_connect


def _say(c, ws, text):
    """Say something that always gets a reply; return the first reply."""
    ws.send_json({"type": "say", "text": text})
    return recv_until(ws, "chat.message")


def _silent(c, ws, text) -> bool:
    """True if saying `text` produced no reply (checked through the persisted log, no blocking read)."""
    before = len(c.get("/api/chat").json())
    ws.send_json({"type": "say", "text": text})
    time.sleep(0.4)
    return len(c.get("/api/chat").json()) == before


def test_no_session_until_started_and_room_is_off_air(config_path):
    from engine.app import create_app

    patch_config(config_path, {"session": {"auto_start": False}})
    with TestClient(create_app(config_path), base_url=BASE) as c:
        s = c.get("/api/session").json()
        assert s["state"] == "none" and s["id"] is None
        # Off air: speech produces nothing and the clip button has nothing to mark.
        with ws_connect(c) as ws:
            assert _silent(c, ws, "crashed into the wall")
        assert c.post("/api/clip", headers=auth_headers(c)).status_code == 409
        r = c.post("/api/session/start", json={"title": "test night"}, headers=auth_headers(c))
        assert r.status_code == 200 and r.json()["state"] == "live" and r.json()["title"] == "test night"
        with ws_connect(c) as ws:
            assert _say(c, ws, "crashed into the wall again")["data"]["handle"]


def test_pause_resume_end_lifecycle(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        h = auth_headers(c)
        sid = c.get("/api/session").json()["id"]
        assert c.post("/api/session/pause", headers=h).json()["state"] == "paused"
        with ws_connect(c) as ws:  # paused: the room says nothing
            assert _silent(c, ws, "crashed into the wall")
        info = c.post("/api/session/resume", headers=h).json()
        assert info["state"] == "live" and info["id"] == sid and info["paused_s"] >= 0.2
        with ws_connect(c) as ws:
            assert _say(c, ws, "crashed into the pole")["data"]["handle"]
        ended = c.post("/api/session/end", headers=h).json()
        assert ended["state"] == "ended" and ended["id"] == sid
        assert ended["summary"]["messages"] >= 1 and ended["summary"]["duration_s"] >= 0
        assert c.get("/api/session").json()["state"] == "none"
        types = [e["type"] for e in c.get("/api/events").json()]
        assert {"session.started", "session.paused", "session.resumed", "session.ended"} <= set(types)
        hist = c.get("/api/sessions").json()
        assert hist[0]["id"] == sid and hist[0]["state"] == "ended" and hist[0]["messages"] >= 1
        detail = c.get(f"/api/sessions/{sid}").json()
        assert detail["chat"] and detail["chat"][0]["handle"] and detail["id"] == sid
        assert c.get("/api/sessions/nope").status_code == 404
        # writes need the token
        assert c.post("/api/session/start").status_code in (401, 403)


def test_session_survives_engine_restart(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        sid = c.get("/api/session").json()["id"]
        with ws_connect(c) as ws:
            _say(c, ws, "crashed into the wall")
        n_before = len(c.get("/api/chat").json())
        assert n_before >= 1
    # The engine stopped: the session is paused, not ended.
    with TestClient(create_app(config_path), base_url=BASE) as c:
        s = c.get("/api/session").json()
        assert s["id"] == sid and s["state"] == "paused" and s["recovered"] is True
        assert len(c.get("/api/chat").json()) == n_before  # the log reloads with the session
        assert c.post("/api/session/resume", headers=auth_headers(c)).json()["state"] == "live"
        with ws_connect(c) as ws:
            _say(c, ws, "crashed into the pole")
        assert len(c.get("/api/chat").json()) > n_before
        hist = c.get("/api/sessions").json()
        assert [x["id"] for x in hist] == [sid]  # one session, not two


def test_clip_marks_a_moment_and_mock_obs_only_logs(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        h = auth_headers(c)
        assert c.post("/api/clip").status_code in (401, 403)
        r = c.post("/api/clip", json={"title": "that jump"}, headers=h)
        assert r.status_code == 200
        d = r.json()
        assert d["title"] == "that jump" and d["by"] == "user"
        assert d["obs"] == {
            "ok": True,
            "mock": True,
            "saved": False,
            "reason": "that jump",
            "moment_id": d["moment_id"],
        }
        moments = c.get("/api/moments").json()
        assert moments[-1]["title"] == "that jump" and moments[-1]["marked_by"] == "user"
        assert moments[-1]["replay_saved"] == 0  # the mock never saves anything
        st = c.get("/api/status").json()
        assert (
            st["obs"]["mode"] == "mock"
            and st["obs"]["connected"] is False
            and st["obs"]["requests_logged"] == 1
        )
        assert "logged" in st["obs"]["note"]
        types = [e["type"] for e in c.get("/api/events").json()]
        assert "clip.marked" in types


def test_websocket_mode_falls_back_to_mock_and_says_so(config_path):
    from engine.app import create_app

    patch_config(config_path, {"obs": {"mode": "websocket"}})
    with TestClient(create_app(config_path), base_url=BASE) as c:
        obs = c.get("/api/status").json()["obs"]
        assert obs["mode"] == "mock" and "not part of Phase 1" in obs["note"]


async def test_strong_key_moments_request_a_replay_save(config_path):
    from tests.sim import Sim

    sim = Sim(config_path, activity="low")
    await sim.start()
    clips = []
    sim.engine.bus.subscribe("clip.marked", lambda ev: clips.append(ev.data))
    await sim.emit({"type": "scene", "kind": "death"})  # score 0.8: below the auto-clip threshold
    assert clips == []
    sim.clock.advance(30)
    await sim.emit({"type": "scene", "kind": "win"})  # comeback, 0.95
    assert len(clips) == 1 and clips[0]["by"] == "director" and clips[0]["obs"]["mock"] is True
    assert clips[0]["obs"]["saved"] is False
    assert sim.engine.obs.calls[0]["action"] == "SaveReplayBuffer"
    sim.close()


def test_scenario_play_goes_live_and_session_pause_pauses_it(config_path):
    from engine.app import create_app

    patch_config(config_path, {"session": {"auto_start": False}})
    with TestClient(create_app(config_path), base_url=BASE) as c:
        h = auth_headers(c)
        assert c.get("/api/session").json()["state"] == "none"
        assert (
            c.post("/api/scenario/play", json={"id": "gta_session", "speed": 20}, headers=h).json()["state"]
            == "playing"
        )
        assert c.get("/api/session").json()["state"] == "live"
        c.post("/api/session/pause", headers=h)
        assert c.get("/api/scenario").json()["state"] == "paused"
        c.post("/api/session/resume", headers=h)
        assert c.get("/api/scenario").json()["state"] == "playing"
        c.post("/api/session/end", headers=h)
        assert c.get("/api/scenario").json()["state"] == "stopped"
