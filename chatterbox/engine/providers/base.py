"""Provider interfaces and the small data types that cross the gateway boundary.

A provider turns a Request into a Response and reports Usage. It never knows about
budgets: the ProviderGateway reserves money before calling and settles after.
Providers must raise one of two error families so the gateway can bill correctly:

* ProviderNotReached: the request definitely never reached the provider (bad config,
  provider missing, refused before anything was sent). Nothing can have been billed.
* ProviderOutcomeUnknown: the request may have reached the provider (timeout, connection
  dropped mid-flight, malformed reply). It may have been billed, so the reservation stays.

Anything else a provider raises is treated as OutcomeUnknown, never as free.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


class ProviderError(Exception):
    """Base class for provider failures."""


class ProviderNotReached(ProviderError):
    """Definitely failed before reaching the provider. Safe to release the reservation."""


class ProviderOutcomeUnknown(ProviderError):
    """The call may have been billed. The reservation must be preserved until reconciled."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    audio_seconds: float = 0.0
    simulated: bool = True  # True for mock providers: no real money moved


@dataclass(frozen=True)
class Request:
    role: str
    prompt: str = ""
    system: str = ""
    max_output_tokens: int = 120
    images: int = 0  # number of 800x450 frames attached (vision)
    audio_seconds: float = 0.0  # for STT
    options: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Response:
    text: str
    usage: Usage
    model: str
    latency_ms: int
    provider: str


@runtime_checkable
class Provider(Protocol):
    name: str
    paid: bool  # False for mock and local providers

    async def complete(self, model: str, req: Request) -> Response: ...


def estimate_tokens(text: str) -> int:
    """Cheap, conservative token estimate (about 3.5 chars per token, rounded up)."""
    return max(1, -(-len(text) // 3)) if text else 0
