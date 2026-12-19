import asyncio

import pytest

from engine.bus import Event, EventBus


async def test_exact_prefix_and_wildcard_subscriptions():
    bus = EventBus()
    got = {"exact": [], "prefix": [], "all": []}
    bus.subscribe("speech.final", lambda e: got["exact"].append(e.type))
    bus.subscribe("speech.*", lambda e: got["prefix"].append(e.type))
    bus.subscribe("*", lambda e: got["all"].append(e.type))
    await bus.publish("speech.final", text="hi")
    await bus.publish("speech.partial", text="h")
    await bus.publish("scene.changed")
    assert got["exact"] == ["speech.final"]
    assert got["prefix"] == ["speech.final", "speech.partial"]
    assert got["all"] == ["speech.final", "speech.partial", "scene.changed"]


async def test_async_handlers_and_failure_isolation(caplog):
    bus = EventBus()
    order = []

    async def slow(e: Event):
        await asyncio.sleep(0.01)
        order.append("slow")

    def boom(e: Event):
        raise RuntimeError("handler exploded")

    bus.subscribe("x", boom)
    bus.subscribe("x", slow)
    bus.subscribe("x", lambda e: order.append("sync"))
    await bus.publish("x")
    assert order == ["slow", "sync"], "a failing handler must not stop the others"
    assert "handler exploded" in caplog.text


async def test_history_and_unsubscribe():
    bus = EventBus(history=3)
    hits = []
    unsub = bus.subscribe("a", lambda e: hits.append(1))
    for _ in range(5):
        await bus.publish("a")
    assert len(bus.history()) == 3
    unsub()
    await bus.publish("a")
    assert len(hits) == 5
    assert bus.subscriber_count() == 0


async def test_threadsafe_publish_requires_bound_loop():
    bus = EventBus()
    with pytest.raises(RuntimeError):
        bus.publish_threadsafe("a")
    bus.bind_loop(asyncio.get_running_loop())
    seen = []
    bus.subscribe("a", lambda e: seen.append(e))
    await asyncio.get_running_loop().run_in_executor(None, lambda: bus.publish_threadsafe("a", n=1))
    await asyncio.sleep(0.05)
    assert seen and seen[0].data == {"n": 1}
