import time

from fastapi.testclient import TestClient

from tests.conftest import BASE, auth_headers, collect_until, recv_until, ws_connect


def test_health_status_and_config_roundtrip(client):
    c = client
    assert c.get("/api/health").json()["ok"] is True
    st = c.get("/api/status").json()
    assert st["mode"] == "mock"
    assert st["budget"]["monthly_usd"] == 25.0 and st["budget"]["session_usd"] == 2.0
    assert "electricity" in st["budget"]["note"] and st["electricity"]["est_usd_per_hour"] > 0
    assert st["session"]["id"] and st["network_guard"] is True

    cfg = c.get("/api/config").json()
    assert cfg["roles"]["chat.default"]["provider"] == "mock"

    h = auth_headers(c)
    bad = c.put("/api/config", json={"budget": {"session_usd": -1}}, headers=h)
    assert bad.status_code == 422

    ok = c.put("/api/config", json={"director": {"activity": "high"}}, headers=h)
    assert ok.status_code == 200 and ok.json()["director"]["activity"] == "high"
    assert c.get("/api/config").json()["director"]["activity"] == "high"


def test_websocket_say_produces_budgeted_reply_and_config_broadcast(client):
    c = client
    with ws_connect(c) as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json()["type"] == "pong"

        ws.send_json({"type": "say", "text": "bro I just crashed into the wall"})
        evs = {e["type"]: e for e in collect_until(ws, "chat.message")}
        ev = evs["speech.final"]
        assert ev["data"]["text"] == "bro I just crashed into the wall" and ev["source"] == "typed"
        call = evs["provider.call"]
        assert call["data"]["status"] == "settled" and call["data"]["simulated"] is True
        msg = evs["chat.message"]
        assert msg["data"]["source"] == "llm:mock" and msg["data"]["text"] and msg["data"]["handle"]

        st = c.get("/api/status").json()
        assert st["budget"]["spent_session_usd"] > 0 and st["budget"]["spent_month_usd"] > 0
        assert st["ledger_rows"] >= 1 and c.get("/api/ledger").json()[0]["status"] == "settled"

        c.put("/api/config", json={"director": {"roast_level": 80}}, headers=auth_headers(c))
        ev = recv_until(ws, "config.changed")
        assert ev["data"]["patch"] == {"director": {"roast_level": 80}}

        ws.send_json({"type": "nope"})
        assert ws.receive_json()["type"] == "error"
        ws.send_text("not json")
        assert ws.receive_json()["type"] == "error"


def test_event_history_and_new_session(client):
    c = client
    types = [e["type"] for e in c.get("/api/events").json()]
    assert "engine.started" in types and "session.started" in types
    first = c.get("/api/status").json()["session"]["id"]
    r = c.post("/api/session/new", json={"game": "GTA"}, headers=auth_headers(c))
    assert r.status_code == 200 and r.json()["id"] != first


def test_startup_under_two_seconds(config_path):
    from engine.app import create_app

    t0 = time.perf_counter()
    app = create_app(config_path)
    with TestClient(app, base_url=BASE) as c:
        c.get("/api/health")
    assert time.perf_counter() - t0 < 2.0


def test_say_endpoint_feeds_speech_like_the_mic_will(client):
    """The Windows mic bridge posts here. Token required; the room reacts like it does to typed speech."""
    from tests.conftest import auth_headers, recv_until, ws_connect

    assert client.post("/api/say", json={"text": "hello"}).status_code == 401
    h = auth_headers(client)
    assert client.post("/api/say", json={"text": "   "}, headers=h).status_code == 422
    with ws_connect(client) as ws:
        r = client.post(
            "/api/say",
            json={"text": "NO WAY I crashed into the pole again", "source": "winspeech"},
            headers=h,
        )
        assert r.status_code == 200 and r.json()["ok"] and r.json()["live"]
        msg = recv_until(ws, "chat.message")
        assert msg["data"]["trigger"] == "crash"
    row = (
        client.app.state.engine.store.connect()
        .execute("SELECT source, text FROM transcript_segments ORDER BY id DESC LIMIT 1")
        .fetchone()
    )
    assert row["source"] == "winspeech" and "pole" in row["text"]
    health = client.get("/api/health").json()
    assert (
        health["ok"]
        and health["python"]
        and health["platform"]
        and health["pid"] > 0
        and "data_dir" in health
    )
