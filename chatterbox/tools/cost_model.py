#!/usr/bin/env python3
"""CHATTERBOX API cost model.

Run:  python3 chatterbox/tools/cost_model.py
Prints per-hour and monthly cost tables for several architectures and
activity levels. All prices and workload assumptions are in one place so
they can be re-checked and changed. Prices are USD list prices as published
in December 2026 (see docs/02-cost-analysis.md for sources).
"""

# ---------------------------------------------------------------- prices
# LLM prices: USD per million tokens.
# Verified 2026-12-19 against official pricing pages (Anthropic, OpenAI, Google,
# Deepgram). Groq is unverified (third-party trackers only).
# in = fresh input, out = output (includes thinking tokens), cr = cache read,
# cw = cache write (5-minute TTL). img = how many tokens an 800x450 frame costs.
LLM = {
    "claude-haiku-5-5":   dict(vendor="Anthropic", **{"in": 0.10, "out": 0.50, "cr": 0.01,  "cw": 0.125}, img=460),
    "claude-sonnet-5-5":  dict(vendor="Anthropic", **{"in": 2.00, "out": 10.0, "cr": 0.10,  "cw": 2.50},  img=480),
    "claude-opus-5-5":    dict(vendor="Anthropic", **{"in": 4.00, "out": 20.0, "cr": 0.20,  "cw": 5.00},  img=480),
    "gpt-5.4-mini":       dict(vendor="OpenAI",    **{"in": 0.75, "out": 4.50, "cr": 0.075, "cw": 0.75},  img=500),
    "gpt-5.4-nano":       dict(vendor="OpenAI",    **{"in": 0.20, "out": 1.25, "cr": 0.02,  "cw": 0.20},  img=500),
    "gemini-3.5-flash-lite": dict(vendor="Google", **{"in": 0.30, "out": 2.50, "cr": 0.03,  "cw": 0.30},  img=500),
    "gemini-3.8-flash":   dict(vendor="Google",    **{"in": 0.75, "out": 3.75, "cr": 0.075, "cw": 0.75},  img=500),
    "groq-llama-3.3-70b": dict(vendor="Groq",      **{"in": 0.59, "out": 0.79, "cr": 0.59,  "cw": 0.59},  img=None),
    "local-ollama":       dict(vendor="local",     **{"in": 0.0,  "out": 0.0,  "cr": 0.0,   "cw": 0.0},   img=0),
}

# Speech-to-text: USD per audio minute.
STT = {
    "deepgram-nova-3-multilingual-stream": dict(per_min=0.0092, billed="stream"),  # regular rate; promo 0.0058
    "deepgram-nova-3-multilingual-promo":  dict(per_min=0.0058, billed="stream"),
    "openai-gpt-transcribe":               dict(per_min=0.0045, billed="speech"),  # chunked, VAD-gated
    "openai-whisper-1":                    dict(per_min=0.0060, billed="speech"),
    "local-faster-whisper":                dict(per_min=0.0,    billed="speech"),
}

WEB_SEARCH_PER_CALL = 0.010   # Anthropic web search tool: $10 per 1,000 searches
ELECTRICITY_PER_HOUR = 0.02   # extra GPU/CPU draw for local STT, ~100 W at $0.17/kWh

# ------------------------------------------------------------- workload
# Per hour of play. "activity" is the Director's chat-activity setting.
ACTIVITY = {
    #              persona calls/hr, vision calls/hr (after frame-diff skipping), web searches/hr
    "low":    dict(persona_calls=60,  vision_calls=60,  web=0),
    "medium": dict(persona_calls=120, vision_calls=150, web=1),
    "high":   dict(persona_calls=240, vision_calls=300, web=3),
}

# Tokens per persona-generation call (one Director "beat" = 1-3 chat messages).
PERSONA_CACHED_PREFIX = 9000   # all 6 voice bibles + house rules, cached once per session
PERSONA_FRESH_INPUT   = 1800   # recent transcript, recent chat, scene state, retrieved memories
PERSONA_OUTPUT        = 250    # ~150 message tokens + ~100 thinking tokens at low effort
CACHE_REWRITES_PER_HR = 2      # prefix re-written after >5 min idle or a settings change

# Tokens per vision call (one 800x450 frame -> compact scene state JSON).
VISION_CACHED_PREFIX  = 1500   # game screen guide + output schema
VISION_FRESH_TEXT     = 150
VISION_OUTPUT         = 90

# Memory + coaching, once per session hour (consolidation scales with session length).
MEMORY_INPUT_PER_HR   = 14000  # transcript (~6.5k) + chat log (~6k) + events (~1.5k)
MEMORY_OUTPUT_PER_HR  = 1500   # facts, jokes, moments, relationships
COACH_INPUT_PER_HR    = 14000
COACH_OUTPUT_PER_HR   = 800

SPEECH_MINUTES_PER_HR = 35     # you talk ~58% of the time; VAD gating sends only speech

# --------------------------------------------------------- architectures
ARCH = {
    "A. Full API":           dict(persona="claude-sonnet-5-5", vision="claude-haiku-5-5", memory="claude-opus-5-5",  stt="deepgram-nova-3-multilingual-stream"),
    "B. Hybrid, Sonnet chat": dict(persona="claude-sonnet-5-5", vision="claude-haiku-5-5", memory="claude-opus-5-5", stt="local-faster-whisper"),
    "C. Hybrid economy":     dict(persona="claude-haiku-5-5",  vision="claude-haiku-5-5", memory="claude-haiku-5-5", stt="local-faster-whisper"),
    "H. Mixed (proposed default)": dict(persona={"claude-haiku-5-5": 0.8, "claude-sonnet-5-5": 0.2}, vision="claude-haiku-5-5", memory="claude-sonnet-5-5", stt="local-faster-whisper"),
    "D. Fully local":        dict(persona="local-ollama",      vision="local-ollama",     memory="local-ollama",     stt="local-faster-whisper"),
    "E. Premium":            dict(persona="claude-opus-5-5",   vision="claude-haiku-5-5", memory="claude-opus-5-5",  stt="local-faster-whisper"),
    "F. OpenAI hybrid":      dict(persona="gpt-5.4-mini",      vision="gpt-5.4-nano",     memory="gpt-5.4-mini",     stt="openai-gpt-transcribe"),
    "G. Google hybrid":      dict(persona="gemini-3.5-flash-lite", vision="gemini-3.5-flash-lite", memory="gemini-3.8-flash", stt="local-faster-whisper"),
}

M = 1_000_000

def persona_cost(model, calls):
    if isinstance(model, dict):  # mixed routing: {model: share of calls}
        return sum(persona_cost(m, calls * share) for m, share in model.items())
    p = LLM[model]
    return (calls * PERSONA_CACHED_PREFIX * p["cr"]
            + calls * PERSONA_FRESH_INPUT * p["in"]
            + calls * PERSONA_OUTPUT * p["out"]
            + CACHE_REWRITES_PER_HR * PERSONA_CACHED_PREFIX * p["cw"]) / M

def vision_cost(model, calls):
    p = LLM[model]
    img = p["img"] or 0
    return (calls * VISION_CACHED_PREFIX * p["cr"]
            + calls * (VISION_FRESH_TEXT + img) * p["in"]
            + calls * VISION_OUTPUT * p["out"]) / M

def memory_cost(model):
    p = LLM[model]
    return ((MEMORY_INPUT_PER_HR + COACH_INPUT_PER_HR) * p["in"]
            + (MEMORY_OUTPUT_PER_HR + COACH_OUTPUT_PER_HR) * p["out"]) / M

def stt_cost(name):
    s = STT[name]
    minutes = 60 if s["billed"] == "stream" else SPEECH_MINUTES_PER_HR
    return minutes * s["per_min"]

def hour(arch, activity):
    a, w = ARCH[arch], ACTIVITY[activity]
    parts = {
        "stt": stt_cost(a["stt"]),
        "llm": persona_cost(a["persona"], w["persona_calls"]),
        "vision": vision_cost(a["vision"], w["vision_calls"]),
        "memory": memory_cost(a["memory"]),
        "web": w["web"] * WEB_SEARCH_PER_CALL,
    }
    # API/provider spend only: what the app's budget gate and ledger track.
    parts["api_total"] = sum(parts.values())
    # Electricity is NOT an API cost and is reported separately, never in the ledger.
    parts["electricity"] = ELECTRICITY_PER_HOUR if ("local" in a["stt"] or "local" in str(a["persona"])) else 0.0
    parts["total"] = parts["api_total"] + parts["electricity"]
    return parts

def fmt(x): return f"${x:,.2f}"

if __name__ == "__main__":
    print("## What one call costs\n")
    print("| Call type | Model | Tokens (cached / fresh / out) | Cost per call | Calls per hour (medium) |")
    print("|---|---|---|---|---|")
    for m in ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "gpt-5.4-mini", "gemini-3.5-flash-lite"):
        c = persona_cost(m, 1) - CACHE_REWRITES_PER_HR * PERSONA_CACHED_PREFIX * LLM[m]["cw"] / M
        print(f"| Persona beat | {m} | {PERSONA_CACHED_PREFIX} / {PERSONA_FRESH_INPUT} / {PERSONA_OUTPUT} | ${c:.4f} | {ACTIVITY['medium']['persona_calls']} |")
    for m in ("claude-haiku-5-5", "gpt-5.4-nano", "gemini-3.5-flash-lite"):
        c = vision_cost(m, 1)
        print(f"| Vision frame | {m} | {VISION_CACHED_PREFIX} / {VISION_FRESH_TEXT}+{LLM[m]['img']} img / {VISION_OUTPUT} | ${c:.4f} | {ACTIVITY['medium']['vision_calls']} |")
    for m in ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"):
        print(f"| Memory + coaching, per session hour | {m} | 0 / {MEMORY_INPUT_PER_HR + COACH_INPUT_PER_HR} / {MEMORY_OUTPUT_PER_HR + COACH_OUTPUT_PER_HR} | ${memory_cost(m):.4f} | 1 |")
    print()
    print("## Per hour of play, medium activity\n")
    print("API spend only. Electricity for local processing is shown in its own column and is not part of any budget.\n")
    print("| Architecture | Speech-to-text | LLM chat | Vision | Memory + coaching | Web search | **AI operating cost / hour** | Electricity / hour (separate) |")
    print("|---|---|---|---|---|---|---|---|")
    for name in ARCH:
        h = hour(name, "medium")
        print(f"| {name} | {fmt(h['stt'])} | {fmt(h['llm'])} | {fmt(h['vision'])} | {fmt(h['memory'])} | {fmt(h['web'])} | **{fmt(h['api_total'])}** | {fmt(h['electricity'])} |")

    print("\n## Monthly AI operating cost (30 days), medium activity\n")
    print("API spend only, excluding electricity.\n")
    print("| Architecture | 1 h/day (30 h) | 2 h/day (60 h) | 4 h/day (120 h) | Electricity at 4 h/day (separate) |")
    print("|---|---|---|---|---|")
    for name in ARCH:
        h = hour(name, "medium"); t = h["api_total"]
        print(f"| {name} | {fmt(t*30)} | {fmt(t*60)} | {fmt(t*120)} | {fmt(h['electricity']*120)} |")

    print("\n## Sensitivity to the activity slider (monthly AI operating cost, 2 h/day)\n")
    print("| Architecture | Low | Medium | High |")
    print("|---|---|---|---|")
    for name in ARCH:
        row = [fmt(hour(name, lvl)["api_total"] * 60) for lvl in ("low", "medium", "high")]
        print(f"| {name} | {row[0]} | {row[1]} | {row[2]} |")

    print("\n## Worst case: high activity, 4 h/day (API spend only)\n")
    print("| Architecture | Monthly AI operating cost |")
    print("|---|---|")
    for name in ARCH:
        print(f"| {name} | {fmt(hour(name, 'high')['api_total'] * 120)} |")
