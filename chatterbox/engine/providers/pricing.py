"""Pricing table: turns Usage into dollars and refuses models whose price is not verified."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml

from engine.paths import DEFAULT_PRICING
from engine.providers.base import Usage


class PricingError(Exception):
    pass


class UnverifiedPricing(PricingError):
    pass


@dataclass(frozen=True)
class Price:
    model: str
    provider: str
    input: float = 0.0  # USD per million tokens
    output: float = 0.0
    cache_read: float = 0.0
    cache_write: float = 0.0
    per_audio_minute: float = 0.0
    image_tokens_800x450: int = 0
    verified: bool = False
    verified_on: str | None = None
    source: str = ""
    stands_in_for: str | None = None

    def cost(self, u: Usage) -> float:
        usd = (
            u.input_tokens * self.input
            + u.output_tokens * self.output
            + u.cached_tokens * self.cache_read
            + u.cache_write_tokens * self.cache_write
        ) / 1_000_000 + (u.audio_seconds / 60.0) * self.per_audio_minute
        return round(usd, 8)

    def estimate(
        self, input_tokens: int, max_output_tokens: int, images: int = 0, audio_seconds: float = 0
    ) -> float:
        """Conservative pre-call estimate: assumes the full output budget is used."""
        return self.cost(
            Usage(
                input_tokens=input_tokens + images * self.image_tokens_800x450,
                output_tokens=max_output_tokens,
                audio_seconds=audio_seconds,
            )
        )


class PricingTable:
    def __init__(self, path: Path | str = DEFAULT_PRICING, allow_unverified: bool = False) -> None:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        self.allow_unverified = allow_unverified
        self.models: dict[str, Price] = {}
        for name, m in (raw.get("models") or {}).items():
            fields = {k: v for k, v in m.items() if k in Price.__dataclass_fields__}
            if fields.get("verified_on") is not None:
                fields["verified_on"] = str(fields["verified_on"])
            self.models[name] = Price(model=name, **fields)
        self.tools: dict[str, float] = dict(raw.get("tools") or {})

    def get(self, model: str) -> Price:
        """Price for a model. Raises UnverifiedPricing unless the table allows unverified prices."""
        try:
            p = self.models[model]
        except KeyError as e:
            raise PricingError(f"no price for model {model!r}") from e
        if not p.verified and not self.allow_unverified:
            raise UnverifiedPricing(
                f"price for {model!r} is not verified (source: {p.source or 'none'}); "
                "set budget.allow_unverified_pricing to route to it anyway"
            )
        return p

    def unverified(self) -> list[str]:
        return sorted(k for k, v in self.models.items() if not v.verified)
