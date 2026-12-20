#!/usr/bin/env python3
"""Phase 2 provider decision: cost per session and per month for each option.

Run:  python3 chatterbox/tools/phase2_costs.py
Companion to docs/12-phase2-provider-decision.md. Prices come from
tools/cost_model.py (list prices verified 2026-12-19/20); the workload here is
the one measured during the Windows validation, not the cost_model.py estimate:
the scripted night produced 50 messages in 13 min 20 s, about 3.75 messages
per minute, below the Director's medium cap of 8 per minute.

API spend only. Electricity for local options is a separate column and is never
part of the $2/session or $25/month budget.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cost_model import LLM, STT

M = 1_000_000

# ------------------------------------------------------------- workload
SESSION_HOURS = 2.0
SESSIONS_PER_MONTH = 30  # the budget's worst case: a 2 h session every day
MESSAGES_PER_HOUR = 225  # measured pace of the scripted night (3.75/min)
BEATS_PER_HOUR = 120  # one Director beat = 1-3 messages; ~1.9 messages per beat

# Tokens per call. The cached prefix is the six voice bibles plus house rules.
CACHED_PREFIX = 9000
FRESH_INPUT_PER_MESSAGE = 1200  # recent transcript, recent chat, scene, memories
FRESH_INPUT_PER_BEAT = 1800
OUTPUT_PER_MESSAGE = 100  # ~40 message tokens + thinking at low effort
OUTPUT_PER_BEAT = 300  # 1-3 messages as JSON + thinking at low effort
CACHE_REWRITES_PER_HOUR = 2  # prefix re-written after >5 min idle

# Once per session hour: memory consolidation + coaching on a real model.
MEMORY_COACH_INPUT = 28000
MEMORY_COACH_OUTPUT = 2300

SPEECH_MINUTES_PER_HOUR = 35  # VAD-gated: only speech is sent to a chunked STT

ELECTRICITY_PER_HOUR = 0.025  # RTX 3060 under inference load, ~150 W at $0.17/kWh


def call_cost(model: str, fresh: int, out: int) -> float:
    p = LLM[model]
    return (CACHED_PREFIX * p["cr"] + fresh * p["in"] + out * p["out"]) / M


def chat_hour(models: dict[str, float], per: str) -> float:
    """models: {model: share of calls}. per: 'message' or 'beat'."""
    if per == "message":
        calls, fresh, out = MESSAGES_PER_HOUR, FRESH_INPUT_PER_MESSAGE, OUTPUT_PER_MESSAGE
    else:
        calls, fresh, out = BEATS_PER_HOUR, FRESH_INPUT_PER_BEAT, OUTPUT_PER_BEAT
    total = 0.0
    for model, share in models.items():
        p = LLM[model]
        total += calls * share * call_cost(model, fresh, out)
        total += CACHE_REWRITES_PER_HOUR * CACHED_PREFIX * p["cw"] / M
    return total


def memory_hour(model: str | None) -> float:
    if model is None:
        return 0.0
    p = LLM[model]
    return (MEMORY_COACH_INPUT * p["in"] + MEMORY_COACH_OUTPUT * p["out"]) / M


def stt_hour(name: str | None) -> float:
    if name is None:
        return 0.0
    s = STT[name]
    minutes = 60 if s["billed"] == "stream" else SPEECH_MINUTES_PER_HOUR
    return minutes * s["per_min"]


OPTIONS = {
    # name: (chat models + shares, per, memory model, stt, local?)
    "1. Haiku 5.5 only, per message": ({"claude-haiku-5-5": 1.0}, "message", None, None, False),
    "2. Haiku 5.5 only, per beat": ({"claude-haiku-5-5": 1.0}, "beat", None, None, False),
    "3. Haiku 80% + Sonnet 20% key moments, per beat": (
        {"claude-haiku-5-5": 0.8, "claude-sonnet-5-5": 0.2},
        "beat",
        None,
        None,
        False,
    ),
    "4. Option 3 + Sonnet memory/coaching": (
        {"claude-haiku-5-5": 0.8, "claude-sonnet-5-5": 0.2},
        "beat",
        "claude-sonnet-5-5",
        None,
        False,
    ),
    "5. Sonnet 5.5 only, per beat": ({"claude-sonnet-5-5": 1.0}, "beat", None, None, False),
    "6. Opus 5.5 only, per beat": ({"claude-opus-5-5": 1.0}, "beat", None, None, False),
    "7. GPT-5.4 mini, per beat": ({"gpt-5.4-mini": 1.0}, "beat", None, None, False),
    "8. GPT-5.4 nano, per beat": ({"gpt-5.4-nano": 1.0}, "beat", None, None, False),
    "9. Gemini 3.5 Flash-Lite, per beat (price unconfirmed)": (
        {"gemini-3.5-flash-lite": 1.0},
        "beat",
        None,
        None,
        False,
    ),
    "10. Local 8B model (Ollama), per beat": ({"local-ollama": 1.0}, "beat", None, None, True),
}

STT_OPTIONS = {
    "Windows offline recognizer (tested, unusable accuracy)": None,
    "Local faster-whisper on the RTX 3060": "local-faster-whisper",
    "OpenAI gpt-transcribe, chunked (third-party price)": "openai-gpt-transcribe",
    "Deepgram Nova-3 multilingual, streaming, promo rate": "deepgram-nova-3-multilingual-promo",
    "Deepgram Nova-3 multilingual, streaming, regular rate": "deepgram-nova-3-multilingual-stream",
}


def fmt(x: float) -> str:
    return f"${x:,.2f}"


def main() -> None:
    print("## What one chat call costs (cached prefix 9,000 tokens)\n")
    print("| Model | Per-message call (1,200 fresh / 100 out) | Per-beat call (1,800 fresh / 300 out) |")
    print("|---|---|---|")
    for m in (
        "claude-haiku-5-5",
        "claude-sonnet-5-5",
        "claude-opus-5-5",
        "gpt-5.4-mini",
        "gpt-5.4-nano",
        "gemini-3.5-flash-lite",
    ):
        a = call_cost(m, FRESH_INPUT_PER_MESSAGE, OUTPUT_PER_MESSAGE)
        b = call_cost(m, FRESH_INPUT_PER_BEAT, OUTPUT_PER_BEAT)
        print(f"| {m} | ${a:.5f} | ${b:.5f} |")

    print(
        f"\n## Chat options: a {SESSION_HOURS:g}-hour session at the measured pace "
        f"({MESSAGES_PER_HOUR} messages/hour)\n"
    )
    print(
        "API spend only. Budget: $2.00 per session, $25.00 per month "
        f"(worst case {SESSIONS_PER_MONTH} sessions of {SESSION_HOURS:g} h).\n"
    )
    print(
        "| Option | Per hour | Per 2 h session | Per month, 60 h | Under $2 / $25? | Electricity (separate) |"
    )
    print("|---|---|---|---|---|---|")
    for name, (models, per, mem, stt, local) in OPTIONS.items():
        h = chat_hour(models, per) + memory_hour(mem) + stt_hour(stt)
        s = h * SESSION_HOURS
        mth = s * SESSIONS_PER_MONTH
        ok = "yes" if (s <= 2.0 and mth <= 25.0) else ("session only" if s <= 2.0 else "NO")
        elec = fmt(ELECTRICITY_PER_HOUR * SESSION_HOURS) + " / session" if local else "none"
        print(f"| {name} | {fmt(h)} | {fmt(s)} | {fmt(mth)} | {ok} | {elec} |")

    print("\n## Speech-to-text options, per 2 h session\n")
    print("| Option | Per hour | Per 2 h session | Per month, 60 h | Electricity (separate) |")
    print("|---|---|---|---|---|")
    for name, key in STT_OPTIONS.items():
        h = stt_hour(key)
        elec = (
            fmt(ELECTRICITY_PER_HOUR * SESSION_HOURS) + " / session"
            if key == "local-faster-whisper"
            else "none"
        )
        print(
            f"| {name} | {fmt(h)} | {fmt(h * SESSION_HOURS)} | {fmt(h * SESSION_HOURS * SESSIONS_PER_MONTH)} | {elec} |"
        )

    print("\n## Recommended combination: option 4 chat + local faster-whisper, per 2 h session\n")
    h = chat_hour({"claude-haiku-5-5": 0.8, "claude-sonnet-5-5": 0.2}, "beat") + memory_hour(
        "claude-sonnet-5-5"
    )
    print(
        f"- API spend: {fmt(h * SESSION_HOURS)} per session, {fmt(h * SESSION_HOURS * SESSIONS_PER_MONTH)} per month at 60 h"
    )
    print(
        f"- Electricity (separate, not budgeted): about {fmt(ELECTRICITY_PER_HOUR * SESSION_HOURS)} per session for GPU speech-to-text"
    )
    print(
        "- Headroom: the $2 session cap is reached only at about "
        f"{2.0 / h:.1f} hours of continuous play at this pace"
    )


if __name__ == "__main__":
    main()
