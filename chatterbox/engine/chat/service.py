r"""M2 reply loop: proves the budgeted path end to end before the Director arrives in M3.

speech.final -> (tier allows paid?) -> gateway chat.default -> chat.message[source=provider]
                                   \-> on BudgetExceeded / provider failure -> local banter line
                                                                          -> chat.message[source=local]

The local fallback is free, instant and always available, so an exhausted budget never
silences the session. M3 replaces the one-liner picker with personas and the BanterEngine.
"""

from __future__ import annotations

import asyncio
import logging
import random

from engine.budget.gate import BudgetExceeded, BudgetGate
from engine.budget.governor import paid_calls_allowed
from engine.bus import Event, EventBus
from engine.providers.base import ProviderError, Request
from engine.providers.gateway import ProviderGateway
from engine.sessions import SessionManager

log = logging.getLogger(__name__)

LOCAL_LINES = {
    "en": ["lmao", "nah", "W", "chat is this real", "bro", "ok that was kinda cold", "we move", "clip it"],
    "es": ["jajaja", "no manches", "eso!", "¿qué fue eso?", "ay no", "vamos vamos", "ya valió", "tremendo"],
}


class ChatService:
    def __init__(
        self,
        bus: EventBus,
        gateway: ProviderGateway,
        gate: BudgetGate,
        sessions: SessionManager,
        seed: int | None = None,
    ) -> None:
        self.bus, self.gateway, self.gate, self.sessions = bus, gateway, gate, sessions
        self.rng = random.Random(seed)
        self.local_replies = 0
        self.provider_replies = 0
        self.tasks: set[asyncio.Task] = set()
        bus.subscribe("speech.final", self.on_speech)

    def on_speech(self, ev: Event) -> None:
        # Never block the bus on a provider call: respond in a task of our own.
        task = asyncio.create_task(self.respond(ev))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def drain(self) -> None:
        if self.tasks:
            await asyncio.gather(*self.tasks, return_exceptions=True)

    def local_line(self, language_mix: int) -> str:
        lang = "es" if self.rng.randint(0, 99) < language_mix else "en"
        return self.rng.choice(LOCAL_LINES[lang])

    async def respond(self, ev: Event) -> None:
        text = str(ev.data.get("text", ""))
        sid = self.sessions.current_id
        snap = self.gate.snapshot(sid)
        cfg = self.gateway.config_mgr.config
        source, reply, usd, reason = "local", None, 0.0, None
        if paid_calls_allowed(snap.tier):
            try:
                resp = await self.gateway.call(
                    Request(
                        role="chat.default", prompt=text, system="You are a chatter.", max_output_tokens=60
                    ),
                    sid,
                )
                source, reply = "provider", resp.text
                usd = self.gateway.pricing.get(resp.model).cost(resp.usage)
            except BudgetExceeded as e:
                reason = f"budget: {e.scope}"
            except ProviderError as e:
                reason = f"provider: {type(e).__name__}"
        else:
            reason = f"tier: {snap.tier}"
        if reply is None:
            reply = self.local_line(cfg.director.language_mix)
            self.local_replies += 1
        else:
            self.provider_replies += 1
        await self.bus.publish(
            Event(
                type="chat.message",
                data={
                    "persona": "chatter",
                    "text": reply,
                    "source": source,
                    "usd": round(usd, 6),
                    "reason": reason,
                    "in_reply_to": text[:80],
                },
                source="chat",
            )
        )
