"""OBS client interface and the Phase 1 mock.

What is real: the interface, the events, the moments rows, the UI wiring.
What is mocked: nothing is sent to OBS. `MockOBS.save_replay_buffer()` logs the request and returns
`saved: False, mock: True`. A later `WebSocketOBS` (obsws-python, OBS 28+) implements the same
three methods; `obs.mode: websocket` in the config will select it once it exists. Until then that
mode falls back to the mock and says so in status.
"""

from __future__ import annotations

import logging
import time
from typing import Any, Protocol

log = logging.getLogger(__name__)


class OBSClient(Protocol):
    mode: str

    def status(self) -> dict[str, Any]: ...

    async def save_replay_buffer(self, reason: str, moment_id: int | None = None) -> dict[str, Any]: ...

    async def close(self) -> None: ...


class MockOBS:
    """Logs what a real client would do. Never saves anything."""

    mode = "mock"

    def __init__(self, note: str | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.note = note

    def status(self) -> dict[str, Any]:
        return {
            "mode": "mock",
            "connected": False,
            "replay_buffer": "not available (mock)",
            "requests_logged": len(self.calls),
            "last_request": self.calls[-1] if self.calls else None,
            "note": self.note
            or "Mock OBS: replay-save requests are logged only. No OBS connection, nothing is saved.",
        }

    async def save_replay_buffer(self, reason: str, moment_id: int | None = None) -> dict[str, Any]:
        call = {"ts": time.time(), "action": "SaveReplayBuffer", "reason": reason, "moment_id": moment_id}
        self.calls.append(call)
        log.info("mock OBS: SaveReplayBuffer requested (%s); nothing saved", reason)
        return {"ok": True, "mock": True, "saved": False, "reason": reason, "moment_id": moment_id}

    async def close(self) -> None:
        return None


def make_obs(mode: str) -> OBSClient:
    if mode == "websocket":
        return MockOBS(
            note="obs.mode is 'websocket' but the OBS WebSocket client is not part of Phase 1; "
            "using the mock. Nothing is sent to OBS."
        )
    return MockOBS()
