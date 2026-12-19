import shutil
from contextlib import contextmanager
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:8711"  # the engine's own origin; Host must match or the security layer refuses
LOCAL_HOST = {"host": "127.0.0.1:8711"}


@pytest.fixture(scope="session", autouse=True)
def _no_outbound_network():
    """The whole suite runs with the network guard installed: any non-loopback connect fails loudly."""
    from engine.safety import netguard

    netguard.install()
    yield
    netguard.uninstall()


@pytest.fixture
def config_path(tmp_path, monkeypatch):
    """A private copy of the shipped config and a private data dir per test."""
    monkeypatch.setenv("CHATTERBOX_DATA_DIR", str(tmp_path / "data"))
    dst = tmp_path / "config.yaml"
    shutil.copy(ROOT / "config" / "config.yaml", dst)
    # Instant replies (pacing is tested in M4) and a live session from the start (M5 tests the lifecycle).
    patch_config(dst, {"director": {"time_scale": 0.0}, "session": {"auto_start": True}})
    return dst


def patch_config(path: Path, patch: dict) -> None:
    raw = yaml.safe_load(path.read_text())
    for section, values in patch.items():
        raw.setdefault(section, {}).update(values)
    path.write_text(yaml.safe_dump(raw, sort_keys=False))


@pytest.fixture
def app(config_path):
    from engine.app import create_app

    return create_app(config_path)


@pytest.fixture
def client(app):
    with TestClient(app, base_url=BASE) as c:
        yield c


def token(c: TestClient) -> str:
    return c.get("/api/token").json()["token"]


def auth_headers(c: TestClient) -> dict[str, str]:
    return {"X-Chatterbox-Token": token(c)}


@contextmanager
def ws_connect(c: TestClient, auth: bool = True):
    """Open the engine WebSocket like the UI does: correct Host, hello consumed, authenticated."""
    with c.websocket_connect("/ws", headers=LOCAL_HOST) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello"
        if auth:
            ws.send_json({"type": "auth", "token": token(c)})
            assert ws.receive_json() == {"type": "auth", "data": {"ok": True}}
        yield ws


def collect_until(ws, type_: str, limit: int = 50) -> list[dict]:
    """Read messages until one of `type_` arrives (inclusive). Returns everything read."""
    out = []
    for _ in range(limit):
        ev = ws.receive_json()
        out.append(ev)
        if ev["type"] == type_:
            return out
    raise AssertionError(f"no {type_} event within {limit} messages: {[e['type'] for e in out]}")


def recv_until(ws, type_: str, limit: int = 50) -> dict:
    return collect_until(ws, type_, limit)[-1]
