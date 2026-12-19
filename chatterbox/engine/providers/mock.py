"""Mock providers for Phase 1. No network, no keys, no money.

They produce plausible text and *simulated* usage priced like the real model they
stand in for, so the budget gate, ledger and UI behave exactly as they will later.
Tests inject failures with `fail_next` / `hang_next` to exercise the gateway's billing paths.
"""

from __future__ import annotations

import asyncio
import random
import time

from engine.providers.base import (
    ProviderNotReached,
    ProviderOutcomeUnknown,
    Request,
    Response,
    Usage,
    estimate_tokens,
)

_LINES = [
    "nah that was actually clean",
    "bro really said that with a straight face",
    "ok but why do you drive like my tía",
    "chat we are witnessing a crime in progress",
    "W take honestly",
    "no mames, you had it and you threw it",
    "I've been here 3 hours and this is peak content",
    "eso eso eso eso",
    "the way you panicked lmao",
    "say that again for the clip",
]


class MockChatProvider:
    name = "mock"
    paid = False

    def __init__(self, latency_s: float = 0.0, seed: int | None = None) -> None:
        self.latency_s = latency_s
        self.rng = random.Random(seed)
        self.calls = 0
        self.fail_next: list[BaseException] = []  # exceptions to raise on the next calls, in order
        self.hang_next: list[float] = []  # seconds to hang on the next calls (for timeout tests)

    async def complete(self, model: str, req: Request) -> Response:
        self.calls += 1
        t0 = time.perf_counter()
        if self.hang_next:
            await asyncio.sleep(self.hang_next.pop(0))
        if self.fail_next:
            raise self.fail_next.pop(0)
        if self.latency_s:
            await asyncio.sleep(self.latency_s)
        # The chat service pre-picks a persona line from the BanterEngine and passes it along, so the
        # budgeted path says exactly what the free path would. A real adapter ignores this option.
        text = str(req.options.get("mock_text") or self.rng.choice(_LINES))
        if req.role == "vision":
            text = "scene: driving, city, night. mood: chaotic."
        elif req.role == "stt":
            text = req.prompt or "(silence)"
        out_tokens = min(req.max_output_tokens, estimate_tokens(text))
        usage = Usage(
            input_tokens=estimate_tokens(req.system) + estimate_tokens(req.prompt) + req.images * 460,
            output_tokens=out_tokens,
            cached_tokens=0,
            cache_write_tokens=0,
            audio_seconds=req.audio_seconds,
            simulated=True,
        )
        return Response(
            text=text,
            usage=usage,
            model=model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            provider=self.name,
        )

    # Test helpers -----------------------------------------------------
    def fail_not_reached(self, msg: str = "simulated: refused before send") -> None:
        self.fail_next.append(ProviderNotReached(msg))

    def fail_unknown(self, msg: str = "simulated: connection lost mid-call") -> None:
        self.fail_next.append(ProviderOutcomeUnknown(msg))

    def fail_unexpected(self, msg: str = "simulated: bug in provider") -> None:
        self.fail_next.append(RuntimeError(msg))

    def hang(self, seconds: float) -> None:
        self.hang_next.append(seconds)


class LocalProvider:
    """Stand-in for on-device models (faster-whisper etc.). Free in API terms; electricity is not billed."""

    name = "local"
    paid = False

    async def complete(self, model: str, req: Request) -> Response:
        t0 = time.perf_counter()
        return Response(
            text=req.prompt,
            usage=Usage(audio_seconds=req.audio_seconds, simulated=False),
            model=model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            provider=self.name,
        )
