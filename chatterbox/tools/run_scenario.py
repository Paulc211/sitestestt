"""Play a scenario headless and print the chat. No HTTP, no window; mock providers only.

    python -m tools.run_scenario --speed 20 --activity medium --scenario gta_session

Prints every message with persona, trigger and source, then pacing statistics the M4 tests check.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import tempfile
from pathlib import Path

from engine.app import Engine
from engine.bus import Event
from engine.paths import DEFAULT_CONFIG


async def run(scenario: str, speed: float, activity: str, config: Path, quiet: bool = False) -> dict:
    engine = Engine(config)
    if activity:
        engine.config_mgr.update({"director": {"activity": activity}}, persist=False)
    engine.bus.bind_loop(asyncio.get_running_loop())
    messages: list[dict] = []
    stimuli: list[Event] = []

    def on_msg(ev: Event) -> None:
        messages.append({**ev.data, "ts": ev.ts, "stream_ts": engine.clock.now()})
        if not quiet:
            d = ev.data
            tag = f"{d['handle']:>15} [{d['trigger']}{' ' + d['lang'] if d['lang'] != 'en' else ''}]"
            print(f"{engine.player.position():7.1f}s  {tag:32} {d['text']}")

    def on_stim(ev: Event) -> None:
        stimuli.append(ev)
        if not quiet:
            what = (
                ev.data.get("text")
                or f"<{ev.data.get('kind')} {ev.data.get('place') or ev.data.get('level') or ''}>"
            )
            print(
                f"{engine.player.position():7.1f}s  {'STREAMER' if ev.type == 'speech.final' else 'SCENE':>15}           {what}"
            )

    def on_note(ev: Event) -> None:
        if not quiet:
            print(f"{engine.player.position():7.1f}s  {'DIRECTOR':>15}           {ev.data['text']}")

    engine.bus.subscribe("chat.message", on_msg)
    engine.bus.subscribe("speech.final", on_stim)
    engine.bus.subscribe("scene.event", on_stim)
    engine.bus.subscribe("director.note", on_note)
    engine.sessions.start()
    ticker = asyncio.create_task(engine.chat.run_ticks())
    await engine.player.play(scenario, speed)
    await engine.player.wait()
    await engine.chat.drain()
    await asyncio.sleep(0.2)
    ticker.cancel()
    engine.sessions.end()
    d = engine.chat.director
    stats = {
        "messages": len(messages),
        "stimuli": d.room.stimuli,
        "zero_message_stimuli": d.room.zero_message_stimuli,
        "zero_fraction": round(d.room.zero_message_stimuli / max(1, d.room.stimuli), 2),
        "pace_cap": d.pace_cap(),
        "max_per_minute": max_per_minute(messages),
        "moments": d.moments,
        "beats": engine.chat.beats,
        "provider_replies": engine.chat.provider_replies,
        "local_replies": engine.chat.local_replies,
    }
    engine.store.close()
    return {"messages": messages, "stats": stats}


def max_per_minute(messages: list[dict]) -> int:
    """Busiest sliding 60 s window in stream time."""
    ts = sorted(m["stream_ts"] for m in messages)
    best, j = 0, 0
    for i, t in enumerate(ts):
        while ts[j] < t - 60:
            j += 1
        best = max(best, i - j + 1)
    return best


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="gta_session")
    ap.add_argument("--speed", type=float, default=20.0)
    ap.add_argument("--activity", default="", choices=["", "low", "medium", "high"])
    ap.add_argument("--config", default=str(DEFAULT_CONFIG))
    args = ap.parse_args()
    # Never write into the user's real data dir from a tool run.
    os.environ.setdefault("CHATTERBOX_DATA_DIR", tempfile.mkdtemp(prefix="chatterbox-scenario-"))
    out = asyncio.run(run(args.scenario, args.speed, args.activity, Path(args.config)))
    print("\n--- stats ---")
    for k, v in out["stats"].items():
        print(f"{k:>22}: {v}")


if __name__ == "__main__":
    main()
