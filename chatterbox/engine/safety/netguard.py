"""Outbound network guard.

Installs a wrapper around socket.connect so that, in the engine process, the only code
that can open a non-loopback connection is code running inside `gateway_scope()`, which
only ProviderGateway enters. A stray SDK call, a plugin, or a bug anywhere else gets
OutboundBlocked *before* a packet leaves the machine. Loopback (the UI, OBS websocket)
is always allowed.

Limits: this is a Python-level guard. It does not constrain child processes or native
libraries that open sockets themselves, and a new thread does not inherit the scope
(contextvars start empty in new threads). Real adapters in Phase 2 must call providers
on the gateway's own task.
"""

from __future__ import annotations

import contextvars
import ipaddress
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

_in_gateway: contextvars.ContextVar[bool] = contextvars.ContextVar("chatterbox_gateway_scope", default=False)
_orig_connect: Any = None
_orig_connect_ex: Any = None
blocked_attempts: list[tuple[str, int]] = []


class OutboundBlocked(PermissionError):
    pass


def in_gateway_scope() -> bool:
    return _in_gateway.get()


@contextmanager
def gateway_scope() -> Iterator[None]:
    token = _in_gateway.set(True)
    try:
        yield
    finally:
        _in_gateway.reset(token)


def _is_loopback(sock: socket.socket, address: Any) -> bool:
    if sock.family not in (socket.AF_INET, socket.AF_INET6):
        return True  # AF_UNIX etc. are local by construction
    host = address[0] if isinstance(address, tuple) else address
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False  # an unresolved hostname: not provably local


def _check(sock: socket.socket, address: Any) -> None:
    if _is_loopback(sock, address) or _in_gateway.get():
        return
    host = address[0] if isinstance(address, tuple) else str(address)
    port = address[1] if isinstance(address, tuple) and len(address) > 1 else 0
    blocked_attempts.append((host, port))
    raise OutboundBlocked(
        f"outbound connection to {host}:{port} blocked: not loopback and not inside ProviderGateway"
    )


def install() -> None:
    global _orig_connect, _orig_connect_ex
    if _orig_connect is not None:
        return
    _orig_connect, _orig_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def connect(self: socket.socket, address: Any) -> None:
        _check(self, address)
        return _orig_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        _check(self, address)
        return _orig_connect_ex(self, address)

    socket.socket.connect = connect  # type: ignore[method-assign]
    socket.socket.connect_ex = connect_ex  # type: ignore[method-assign]


def uninstall() -> None:
    global _orig_connect, _orig_connect_ex
    if _orig_connect is None:
        return
    socket.socket.connect = _orig_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = _orig_connect_ex  # type: ignore[method-assign]
    _orig_connect = _orig_connect_ex = None


def installed() -> bool:
    return _orig_connect is not None
