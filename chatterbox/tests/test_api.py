import time

from fastapi.testclient import TestClient


def test_health_status_and_config_roundtrip(app):
    with TestClient(app) as c:
        assert c.get("/api/health").json()["ok"] is True
        st = c.get("/api/status").json()
        assert st["mode"] == "mock"
        assert st["budget"]["monthly_usd"] == 25.0 and st["budget"]["session_usd"] == 2.0
        assert "electricity" in st["budget"]["note"]

        cfg = c.get("/api/config").json()
        assert cfg["roles"]["chat.default"]["provider"] == "mock"

        bad = c.put("/api/config", json={"budget": {"session_usd": -1}})
        assert bad.status_code == 422

        ok = c.put("/api/config", json={"director": {"activity": "high"}})
        assert ok.status_code == 200 and ok.json()["director"]["activity"] == "high"
        assert c.get("/api/config").json()["director"]["activity"] == "high"


def test_websocket_hello_ping_say_and_config_broadcast(app):
    with TestClient(app) as c, c.websocket_connect("/ws") as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["data"]["mode"] == "mock"

        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

        ws.send_json({"type": "say", "text": "bro did y'all see that"})
        ev = ws.receive_json()
        assert (
            ev["type"] == "speech.final"
            and ev["data"]["text"] == "bro did y'all see that"
            and ev["source"] == "typed"
        )

        c.put("/api/config", json={"director": {"roast_level": 80}})
        ev = ws.receive_json()
        assert ev["type"] == "config.changed" and ev["data"]["patch"] == {"director": {"roast_level": 80}}

        ws.send_json({"type": "nope"})
        assert ws.receive_json()["type"] == "error"
        ws.send_text("not json")
        assert ws.receive_json()["type"] == "error"


def test_event_history_endpoint(app):
    with TestClient(app) as c:
        types = [e["type"] for e in c.get("/api/events").json()]
        assert "engine.started" in types


def test_startup_under_two_seconds(config_path):
    from engine.app import create_app

    t0 = time.perf_counter()
    app = create_app(config_path)
    with TestClient(app) as c:
        c.get("/api/health")
    assert time.perf_counter() - t0 < 2.0
