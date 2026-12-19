"""Maps config roles to provider instances.

Phase 1 registers only `mock` and `local`. Names of real providers are *known* so the
config can mention them, but resolving one raises ProviderUnavailable: there are no
adapters, no SDKs and no keys in this build. The gateway turns that into a free,
definite failure and the caller falls back to local banter.
"""

from __future__ import annotations

from engine.providers.base import Provider, ProviderNotReached
from engine.providers.mock import LocalProvider, MockChatProvider
from engine.settings.config import AppConfig, RoleRoute

PAID_PROVIDER_NAMES = frozenset({"anthropic", "openai", "google", "deepgram", "groq"})


class ProviderUnavailable(ProviderNotReached):
    pass


class ProviderRegistry:
    def __init__(self, mock: MockChatProvider | None = None) -> None:
        self._providers: dict[str, Provider] = {
            "mock": mock or MockChatProvider(),
            "local": LocalProvider(),
        }

    @property
    def mock(self) -> MockChatProvider:
        return self._providers["mock"]  # type: ignore[return-value]

    def available(self) -> list[str]:
        return sorted(self._providers)

    def resolve(self, cfg: AppConfig, role: str) -> tuple[Provider, RoleRoute]:
        try:
            route = cfg.roles[role]
        except KeyError as e:
            raise ProviderUnavailable(f"unknown role {role!r}") from e
        prov = self._providers.get(route.provider)
        if prov is None:
            if route.provider in PAID_PROVIDER_NAMES:
                raise ProviderUnavailable(
                    f"provider {route.provider!r} has no adapter in this build (Phase 1 is mock-only)"
                )
            raise ProviderUnavailable(f"unknown provider {route.provider!r}")
        return prov, route
