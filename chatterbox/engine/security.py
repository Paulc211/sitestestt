"""Local API security.

Threat model: the engine listens on loopback only, so attackers are (a) web pages in the
user's browser trying to reach 127.0.0.1 cross-origin or via DNS rebinding, and (b) other
processes on the machine. Same-user processes are inside the trust boundary (they can read
the user's files anyway); other users are kept out by the token file's permissions.

Controls, in order of evaluation (pure ASGI middleware, applies to HTTP and WebSocket):
1. Host header must be the engine's own loopback host:port (defeats DNS rebinding).
2. If an Origin header is present it must be the engine's own origin or a configured dev
   origin (defeats cross-site requests and cross-site WebSocket hijacking).
3. Mutating HTTP methods under /api need `X-Chatterbox-Token`; WebSocket control messages
   need a prior `auth` message. The token is random per launch, served at /api/token (which
   a foreign page cannot read: no CORS headers are ever sent), and saved to the data dir.
4. Response hardening: nosniff, no-referrer, no-store on /api, a CSP on the HTML shell,
   and body/message size caps.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
from pathlib import Path
from typing import Any

MAX_BODY_BYTES = 64 * 1024
MAX_WS_MESSAGE_BYTES = 16 * 1024
TOKEN_HEADER = b"x-chatterbox-token"
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
    "connect-src 'self' ws: wss:; font-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def write_token_file(path: Path, token: str) -> None:
    """Owner-only file. 0600 is honoured on POSIX; on Windows the per-user data dir's ACL does the job."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


class SecurityPolicy:
    def __init__(self, host: str, port: int, dev_origins: list[str], require_token: bool, token: str) -> None:
        hosts = {host, "127.0.0.1", "localhost", "[::1]"}
        self.allowed_hosts = {f"{h}:{port}" for h in hosts} | hosts  # with and without explicit port
        self.allowed_origins = {f"http://{h}:{port}" for h in hosts} | set(dev_origins)
        self.require_token = require_token
        self.token = token

    def token_ok(self, presented: str | None) -> bool:
        if not self.require_token:
            return True
        return bool(presented) and hmac.compare_digest(presented or "", self.token)

    def check_host(self, host: str | None) -> bool:
        return bool(host) and host.lower() in self.allowed_hosts

    def check_origin(self, origin: str | None) -> bool:
        return origin is None or origin.lower() in {o.lower() for o in self.allowed_origins}


def _header(scope: dict[str, Any], name: bytes) -> str | None:
    for k, v in scope.get("headers", []):
        if k == name:
            return v.decode("latin-1")
    return None


class SecurityMiddleware:
    def __init__(self, app: Any, policy: SecurityPolicy) -> None:
        self.app = app
        self.policy = policy

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        host, origin = _header(scope, b"host"), _header(scope, b"origin")
        path: str = scope.get("path", "")
        if not self.policy.check_host(host):
            await self._reject(scope, send, 403, "forbidden host")
            return
        if not self.policy.check_origin(origin):
            await self._reject(scope, send, 403, "forbidden origin")
            return
        if scope["type"] == "http":
            method = scope.get("method", "GET")
            if path.startswith("/api") and method in MUTATING:
                if not self.policy.token_ok(_header(scope, TOKEN_HEADER)):
                    await self._reject(scope, send, 401, "missing or invalid token")
                    return
                cl = _header(scope, b"content-length")
                if cl and cl.isdigit() and int(cl) > MAX_BODY_BYTES:
                    await self._reject(scope, send, 413, "body too large")
                    return
            send = self._hardened(send, path)
        await self.app(scope, receive, send)

    def _hardened(self, send: Any, path: str) -> Any:
        async def _send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((b"x-content-type-options", b"nosniff"))
                headers.append((b"referrer-policy", b"no-referrer"))
                if path.startswith("/api"):
                    headers.append((b"cache-control", b"no-store"))
                ctype = next((v for k, v in headers if k == b"content-type"), b"")
                if ctype.startswith(b"text/html"):
                    headers.append((b"content-security-policy", CSP.encode()))
                message["headers"] = headers
            await send(message)

        return _send

    async def _reject(self, scope: dict[str, Any], send: Any, status: int, reason: str) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 4403 if status == 403 else 4401, "reason": reason})
            return
        body = json.dumps({"detail": reason}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
