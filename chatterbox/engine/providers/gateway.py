"""ProviderGateway: the single path from the engine to any AI provider.

    reserve -> call (inside the network-guard scope, with a timeout) -> settle | release | hold

Nothing else in the engine may import a provider or open an outbound connection; see
engine/safety/netguard.py and tests/test_isolation.py.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from engine.budget.gate import BudgetExceeded, BudgetGate, Reservation
from engine.budget.ledger import LedgerRow
from engine.bus import EventBus
from engine.providers.base import (
    ProviderError,
    ProviderNotReached,
    ProviderOutcomeUnknown,
    Request,
    Response,
    estimate_tokens,
)
from engine.providers.pricing import PricingError, PricingTable
from engine.providers.registry import ProviderRegistry
from engine.safety import netguard
from engine.settings.config import ConfigManager

log = logging.getLogger(__name__)


class ProviderGateway:
    def __init__(
        self,
        registry: ProviderRegistry,
        pricing: PricingTable,
        gate: BudgetGate,
        config_mgr: ConfigManager,
        bus: EventBus | None = None,
    ) -> None:
        self.registry = registry
        self.pricing = pricing
        self.gate = gate
        self.config_mgr = config_mgr
        self.bus = bus
        self.calls = 0

    async def _emit(self, **data: Any) -> None:
        if self.bus is not None:
            await self.bus.publish("provider.call", **data)

    async def call(self, req: Request, session_id: str | None) -> Response:
        """Run one provider call under budget control. Raises BudgetExceeded or a ProviderError."""
        cfg = self.config_mgr.config
        self.calls += 1
        t0 = time.perf_counter()

        # 1. Resolve provider and verified price. Failures here never reached a provider: free.
        try:
            provider, route = self.registry.resolve(cfg, req.role)
            price = self.pricing.get(route.model)
        except (ProviderNotReached, PricingError) as e:
            route = cfg.roles.get(req.role)
            self.gate.ledger.insert(
                LedgerRow(
                    role=req.role,
                    provider=route.provider if route else "?",
                    model=route.model if route else "?",
                    status="failed",
                    usd=0.0,
                    session_id=session_id,
                    note=f"not reached: {e}",
                )
            )
            await self._emit(role=req.role, status="failed", reason=str(e), usd=0.0)
            raise ProviderNotReached(str(e)) from e

        # 2. Local providers: no money, no reservation. Electricity is not recorded.
        if provider.name == "local":
            resp = await provider.complete(route.model, req)
            self.gate.ledger.insert(
                LedgerRow(
                    role=req.role,
                    provider="local",
                    model=route.model,
                    status="local",
                    usd=0.0,
                    session_id=session_id,
                    audio_seconds=req.audio_seconds,
                    simulated=False,
                    latency_ms=resp.latency_ms,
                )
            )
            return resp

        # 3. Reserve a conservative estimate. BudgetExceeded means no call is made.
        est = price.estimate(
            estimate_tokens(req.system) + estimate_tokens(req.prompt),
            req.max_output_tokens,
            req.images,
            req.audio_seconds,
        )
        res: Reservation = self.gate.reserve(
            role=req.role,
            provider=provider.name,
            model=route.model,
            est_usd=est,
            session_id=session_id,
            simulated=not provider.paid,
        )

        # 4. Call, classify the outcome, and update the reservation exactly once.
        try:
            with netguard.gateway_scope():
                resp = await asyncio.wait_for(
                    provider.complete(route.model, req), timeout=cfg.budget.call_timeout_s
                )
        except ProviderNotReached as e:
            self.gate.release(res, f"not reached: {e}")
            await self._emit(role=req.role, status="failed", reason=str(e), usd=0.0, est_usd=est)
            raise
        except TimeoutError as e:
            self.gate.hold_unknown(res, f"timeout after {cfg.budget.call_timeout_s}s")
            await self._emit(role=req.role, status="unknown", reason="timeout", usd=est, est_usd=est)
            raise ProviderOutcomeUnknown("timeout") from e
        except asyncio.CancelledError:
            self.gate.hold_unknown(res, "cancelled mid-call (shutdown?)")
            raise
        except ProviderError as e:  # ProviderOutcomeUnknown or an unclassified ProviderError
            self.gate.hold_unknown(res, f"unknown outcome: {e}")
            await self._emit(role=req.role, status="unknown", reason=str(e), usd=est, est_usd=est)
            raise ProviderOutcomeUnknown(str(e)) from e
        except Exception as e:
            self.gate.hold_unknown(res, f"unexpected {type(e).__name__}: {e}")
            await self._emit(
                role=req.role, status="unknown", reason=f"{type(e).__name__}: {e}", usd=est, est_usd=est
            )
            raise ProviderOutcomeUnknown(f"{type(e).__name__}: {e}") from e

        usd = price.cost(resp.usage)
        u = resp.usage
        self.gate.settle(
            res,
            usd,
            usage={
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cached_tokens": u.cached_tokens,
                "cache_write_tokens": u.cache_write_tokens,
                "audio_seconds": u.audio_seconds,
            },
            latency_ms=resp.latency_ms,
        )
        await self._emit(
            role=req.role,
            provider=provider.name,
            model=route.model,
            status="settled",
            usd=usd,
            est_usd=est,
            simulated=u.simulated,
            latency_ms=resp.latency_ms,
            total_ms=int((time.perf_counter() - t0) * 1000),
        )
        return resp


__all__ = [
    "BudgetExceeded",
    "ProviderGateway",
    "ProviderNotReached",
    "ProviderOutcomeUnknown",
    "Request",
    "Response",
]
