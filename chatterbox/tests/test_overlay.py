"""M5: the OBS overlay page. Served transparent, read-only, no token."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import BASE, LOCAL_HOST, auth_headers, recv_until

ROOT = Path(__file__).resolve().parents[1]


def test_overlay_page_is_served_with_the_csp_and_no_token(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        r = c.get("/overlay")
        assert r.status_code == 200 and "text/html" in r.headers["content-type"]
        assert (
            "content-security-policy" in r.headers
            and "script-src 'self'" in r.headers["content-security-policy"]
        )
        assert "<script" in r.text and "inline" not in r.text  # scripts are files, allowed by the CSP
        ov = c.get("/api/status").json()["overlay"]
        assert ov["url"].endswith("/overlay") and ov["max_messages"] == 8


def test_overlay_socket_is_read_only(config_path):
    """The overlay never authenticates: it receives chat but cannot write (so a Browser Source
    cannot be turned into a control channel)."""
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        with c.websocket_connect("/ws", headers=LOCAL_HOST) as ws:
            hello = ws.receive_json()
            assert hello["type"] == "hello" and "overlay" in hello["data"]
            ws.send_json({"type": "say", "text": "crashed into the wall"})
            err = recv_until(ws, "error")
            assert err["data"]["code"] == 401
        # A real client with the token makes the room speak; the overlay socket receives it.
        with (
            c.websocket_connect("/ws", headers=LOCAL_HOST) as overlay,
            c.websocket_connect("/ws", headers=LOCAL_HOST) as ctl,
        ):
            overlay.receive_json()
            ctl.receive_json()
            ctl.send_json({"type": "auth", "token": auth_headers(c)["X-Chatterbox-Token"]})
            assert recv_until(ctl, "auth")["data"]["ok"] is True
            ctl.send_json({"type": "say", "text": "crashed into the pole"})
            msg = recv_until(overlay, "chat.message")
            assert msg["data"]["handle"] and msg["data"]["color"].startswith("#")


def _playwright_available() -> bool:
    """node present and `require('playwright')` resolvable (ui/node_modules or NODE_PATH). On the
    Windows PC node exists without playwright, so checking node alone was not enough."""
    if shutil.which("node") is None:
        return False
    env = {
        **os.environ,
        "NODE_PATH": os.pathsep.join(
            p for p in (str(ROOT / "ui" / "node_modules"), os.environ.get("NODE_PATH", "")) if p
        ),
    }
    try:
        r = subprocess.run(
            ["node", "-e", "require.resolve('playwright')"],
            env=env,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


@pytest.mark.skipif(not _playwright_available(), reason="needs node + playwright (the live check runs it)")
def test_overlay_renders_transparent_in_chromium(config_path, tmp_path):
    """Real browser: the page background is fully transparent and a message card is drawn."""
    import uvicorn

    from engine.app import create_app

    app = create_app(config_path)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=8711, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    try:
        env = {
            **os.environ,
            "NODE_PATH": os.pathsep.join(
                p for p in (str(ROOT / "ui" / "node_modules"), os.environ.get("NODE_PATH", "")) if p
            ),
        }
        out = subprocess.run(
            ["node", str(ROOT / "tools" / "check_overlay.cjs"), str(tmp_path / "overlay.png")],
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        assert out.returncode == 0, out.stdout + out.stderr
        result = json.loads(out.stdout.strip().splitlines()[-1])
        assert result["corner_alpha"] == [0, 0, 0, 0], result  # nothing painted outside the cards
        assert result["card_alpha"] > 200 and result["messages"] >= 1, result
        assert result["console_errors"] == [], result
    finally:
        server.should_exit = True
        t.join(timeout=5)
