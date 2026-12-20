"""Local API security: host/origin checks, token for writes, hardening headers."""

import os
import sys

import pytest
from fastapi.testclient import TestClient

from engine.paths import UI_DIST
from tests.conftest import BASE, LOCAL_HOST, auth_headers, patch_config, recv_until, token, ws_connect


def test_foreign_host_is_refused_dns_rebinding(client):
    assert client.get("/api/status", headers={"host": "evil.example"}).status_code == 403
    assert client.get("/api/status", headers={"host": "testserver"}).status_code == 403
    # WebSocket with a foreign Host is closed before accept
    with pytest.raises(Exception) as e, client.websocket_connect("/ws", headers={"host": "evil.example"}):
        pass
    assert getattr(e.value, "code", None) == 4403
    assert client.get("/api/status", headers={"host": "localhost:8711"}).status_code == 200


def test_foreign_origin_is_refused_cross_site(client):
    assert client.get("/api/token", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/token", headers={"origin": "null"}).status_code == 403
    assert client.get("/api/token", headers={"origin": "http://127.0.0.1:8711"}).status_code == 200
    with (
        pytest.raises(Exception) as e,
        client.websocket_connect("/ws", headers={**LOCAL_HOST, "origin": "https://evil.example"}),
    ):
        pass
    assert getattr(e.value, "code", None) == 4403


def test_dev_origin_only_when_configured(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        assert c.get("/api/status", headers={"origin": "http://localhost:5173"}).status_code == 403
    patch_config(config_path, {"app": {"dev_origins": ["http://localhost:5173"]}})
    with TestClient(create_app(config_path), base_url=BASE) as c:
        assert c.get("/api/status", headers={"origin": "http://localhost:5173"}).status_code == 200


def test_writes_need_the_launch_token(client):
    c = client
    body = {"director": {"activity": "low"}}
    assert c.put("/api/config", json=body).status_code == 401
    assert c.put("/api/config", json=body, headers={"X-Chatterbox-Token": "nope"}).status_code == 401
    assert c.post("/api/session/new", json={}).status_code == 401
    assert c.put("/api/config", json=body, headers=auth_headers(c)).status_code == 200
    assert c.get("/api/config").status_code == 200  # reads stay open on loopback


def test_websocket_controls_need_auth_reads_do_not(client):
    c = client
    with ws_connect(c, auth=False) as ws:
        ws.send_json({"type": "status"})
        assert ws.receive_json()["type"] == "status"
        ws.send_json({"type": "say", "text": "hi"})
        err = ws.receive_json()
        assert err["type"] == "error" and err["data"]["code"] == 401
        ws.send_json({"type": "auth", "token": "wrong"})
        assert ws.receive_json()["data"]["ok"] is False
        ws.send_json({"type": "auth", "token": token(c)})
        assert ws.receive_json()["data"]["ok"] is True
        ws.send_json({"type": "say", "text": "hi"})
        assert ws.receive_json()["type"] == "speech.final"
        ws.send_text("x" * 20_000)
        assert "too large" in recv_until(ws, "error")["data"]["message"]


def test_token_file_is_private_and_rotates_per_launch(config_path):
    from engine.app import create_app

    app1 = create_app(config_path)
    path = app1.state.engine.data_dir / "engine.token"
    t1 = path.read_text()
    assert t1 == app1.state.engine.token and len(t1) >= 40
    if sys.platform != "win32":
        assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    app2 = create_app(config_path)
    assert path.read_text() == app2.state.engine.token != t1


def test_hardening_headers_and_size_cap(client):
    c = client
    r = c.get("/api/status")
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["cache-control"] == "no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "access-control-allow-origin" not in r.headers  # never CORS-enabled
    big = {"director": {"activity": "x" * 70_000}}
    assert c.put("/api/config", json=big, headers=auth_headers(c)).status_code == 413
    if UI_DIST.exists():
        html = c.get("/")
        assert html.status_code == 200 and "frame-ancestors 'none'" in html.headers["content-security-policy"]


def test_require_token_can_be_disabled_explicitly(config_path):
    from engine.app import create_app

    patch_config(config_path, {"app": {"require_token": False}})
    with TestClient(create_app(config_path), base_url=BASE) as c:
        assert c.put("/api/config", json={"director": {"activity": "low"}}).status_code == 200


def test_engine_refuses_non_loopback_bind(config_path):
    from engine.app import create_app

    patch_config(config_path, {"app": {"host": "0.0.0.0"}})
    with pytest.raises(Exception, match="loopback"):
        create_app(config_path)


def test_port_override_is_what_the_host_check_expects(config_path):
    """`python -m engine.main --port 8799` must not refuse every request as a foreign host (found while
    rehearsing the Windows smoke run)."""
    from fastapi.testclient import TestClient

    from engine.app import create_app

    app = create_app(config_path, port=8799)
    with TestClient(app, base_url="http://127.0.0.1:8799") as c:
        assert c.get("/api/health").status_code == 200
    with TestClient(app, base_url="http://127.0.0.1:8711") as c:
        assert c.get("/api/health").status_code == 403
