"""Provider isolation: no code path can reach a paid provider except through ProviderGateway."""

import ast
import asyncio
import socket
from pathlib import Path

import pytest

from engine.providers.registry import PAID_PROVIDER_NAMES, ProviderRegistry
from engine.safety import netguard
from tests.conftest import ROOT

ENGINE = ROOT / "engine"
# SDKs and HTTP clients may only ever appear under engine/providers/adapters/ (Phase 2).
FORBIDDEN_IMPORTS = {
    "anthropic",
    "openai",
    "google",
    "google.genai",
    "deepgram",
    "groq",
    "httpx",
    "requests",
    "aiohttp",
    "urllib.request",
    "urllib3",
    "http.client",
    "websockets",
    "websocket",
}
ADAPTER_DIR = ENGINE / "providers" / "adapters"
# Only these modules may touch provider instances directly.
MAY_IMPORT_PROVIDERS = {"engine/providers/gateway.py", "engine/providers/registry.py", "engine/app.py"}


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
            out.update(f"{node.module}.{a.name}" for a in node.names)
    return out


def test_no_sdk_or_http_client_outside_adapters():
    offenders = {}
    for py in ENGINE.rglob("*.py"):
        if ADAPTER_DIR in py.parents:
            continue
        bad = {i for i in _imports(py) if i in FORBIDDEN_IMPORTS or i.split(".")[0] in FORBIDDEN_IMPORTS}
        if bad:
            offenders[str(py.relative_to(ROOT))] = bad
    assert not offenders, f"paid-provider or HTTP imports outside the gateway boundary: {offenders}"


def test_only_gateway_and_app_import_provider_implementations():
    offenders = {}
    for py in ENGINE.rglob("*.py"):
        rel = str(py.relative_to(ROOT)).replace("\\", "/")
        if rel.startswith("engine/providers/"):
            continue
        hits = {
            i for i in _imports(py) if i.startswith(("engine.providers.mock", "engine.providers.registry"))
        }
        if hits and rel not in MAY_IMPORT_PROVIDERS:
            offenders[rel] = hits
    assert not offenders, f"modules bypassing ProviderGateway: {offenders}"


def test_socket_module_only_used_by_netguard():
    # as_posix: on Windows relative_to gives backslashes (found on the Windows validation run)
    users = [p.relative_to(ROOT).as_posix() for p in ENGINE.rglob("*.py") if "socket" in _imports(p)]
    assert users == ["engine/safety/netguard.py"], users


def test_registry_has_no_paid_providers_in_phase1():
    reg = ProviderRegistry()
    assert set(reg.available()) == {"mock", "local"}
    assert not (set(reg.available()) & PAID_PROVIDER_NAMES)
    assert all(not reg._providers[n].paid for n in reg.available())


def test_netguard_blocks_outbound_outside_gateway_scope():
    assert netguard.installed()
    with pytest.raises(netguard.OutboundBlocked):
        socket.create_connection(("192.0.2.1", 443), timeout=0.2)  # TEST-NET: never routed, never reached
    s = socket.socket()
    with pytest.raises(netguard.OutboundBlocked):
        s.connect(("api.anthropic.com", 443))  # refused before any DNS lookup or packet
    s.close()
    assert netguard.blocked_attempts[-1] == ("api.anthropic.com", 443)


async def test_netguard_blocks_asyncio_connections_too():
    with pytest.raises(netguard.OutboundBlocked):
        await asyncio.wait_for(asyncio.open_connection("192.0.2.1", 443), timeout=2)


def test_netguard_wraps_a_proactor_style_connect():
    """Windows' IocpProactor.connect bypasses socket.connect (seen on the Windows run). The wrapper
    netguard installs there is exercised here on a stand-in class, so the check runs on every platform."""
    calls = []

    class FakeProactor:
        def connect(self, conn, address):
            calls.append(address)
            return "future"

    saved = (netguard._orig_proactor_connect, netguard._proactor_cls)
    netguard._orig_proactor_connect = netguard._proactor_cls = None
    try:
        netguard.guard_proactor(FakeProactor)
        s = socket.socket()
        try:
            with pytest.raises(netguard.OutboundBlocked):
                FakeProactor().connect(s, ("192.0.2.1", 443))
            assert FakeProactor().connect(s, ("127.0.0.1", 8711)) == "future"
            with netguard.gateway_scope():
                assert FakeProactor().connect(s, ("192.0.2.1", 443)) == "future"
        finally:
            s.close()
        assert calls == [("127.0.0.1", 8711), ("192.0.2.1", 443)]
    finally:
        netguard._orig_proactor_connect, netguard._proactor_cls = saved


def test_netguard_allows_loopback_and_gateway_scope(monkeypatch):
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    with socket.create_connection(srv.getsockname(), timeout=1):
        pass  # loopback is always fine: UI, OBS websocket
    srv.close()

    seen = []
    monkeypatch.setattr(netguard, "_orig_connect", lambda self, addr: seen.append(addr))
    s = socket.socket()
    with pytest.raises(netguard.OutboundBlocked):
        s.connect(("192.0.2.1", 443))
    with netguard.gateway_scope():
        s.connect(("192.0.2.1", 443))  # inside the gateway the real connect would run
    assert seen == [("192.0.2.1", 443)] and not netguard.in_gateway_scope()
    s.close()
