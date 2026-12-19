"""ProviderGateway: every outcome maps to exactly one ledger state."""

import asyncio

import pytest

from engine.budget.gate import BudgetExceeded, BudgetGate
from engine.budget.ledger import Ledger
from engine.memory.store import MemoryStore
from engine.providers.base import ProviderNotReached, ProviderOutcomeUnknown, Request
from engine.providers.gateway import ProviderGateway
from engine.providers.pricing import PricingTable
from engine.providers.registry import ProviderRegistry
from engine.settings.config import ConfigManager


@pytest.fixture
def gw(config_path, tmp_path):
    cm = ConfigManager(config_path)
    store = MemoryStore(tmp_path / "gw.db")
    gate = BudgetGate(Ledger(store), cm)
    reg = ProviderRegistry()
    return ProviderGateway(reg, PricingTable(allow_unverified=False), gate, cm)


REQ = Request(
    role="chat.default", prompt="yo chat what was that", system="You are a chatter.", max_output_tokens=60
)


async def test_success_settles_at_actual_cost(gw):
    resp = await gw.call(REQ, "s1")
    row = gw.gate.ledger.rows()[0]
    assert resp.text and row["status"] == "settled" and 0 < row["usd"] <= row["est_usd"]
    assert row["output_tokens"] == resp.usage.output_tokens and row["simulated"] == 1


async def test_not_reached_is_free(gw):
    gw.registry.mock.fail_not_reached()
    with pytest.raises(ProviderNotReached):
        await gw.call(REQ, "s1")
    row = gw.gate.ledger.rows()[0]
    assert row["status"] == "failed" and row["usd"] == 0.0 and gw.gate.snapshot("s1").spent_session_usd == 0.0


@pytest.mark.parametrize("inject", ["fail_unknown", "fail_unexpected"])
async def test_unknown_and_unexpected_errors_keep_the_reservation(gw, inject):
    getattr(gw.registry.mock, inject)()
    with pytest.raises(ProviderOutcomeUnknown):
        await gw.call(REQ, "s1")
    row = gw.gate.ledger.rows()[0]
    assert row["status"] == "unknown" and row["usd"] == row["est_usd"] > 0
    assert gw.gate.snapshot("s1").spent_session_usd == pytest.approx(row["est_usd"])


async def test_timeout_is_held_as_unknown_then_reconciled(gw, config_path):
    gw.config_mgr.update({"budget": {"call_timeout_s": 0.05}}, persist=False)
    gw.registry.mock.hang(2.0)
    with pytest.raises(ProviderOutcomeUnknown, match="timeout"):
        await gw.call(REQ, "s1")
    row = gw.gate.ledger.rows()[0]
    assert row["status"] == "unknown" and "timeout" in row["note"]
    snap = gw.gate.snapshot("s1")
    assert snap.unknown_rows == 1 and snap.spent_session_usd == pytest.approx(row["est_usd"])
    assert gw.gate.reconcile(row["id"], 0.000004, "usage page says 4e-6")
    assert gw.gate.snapshot("s1").spent_session_usd == pytest.approx(0.000004)


async def test_cancelled_mid_call_is_unknown(gw):
    gw.registry.mock.hang(5.0)
    task = asyncio.create_task(gw.call(REQ, "s1"))
    await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert gw.gate.ledger.rows()[0]["status"] == "unknown"


async def test_budget_exceeded_makes_no_call(gw):
    gw.config_mgr.update({"budget": {"session_usd": 0.0}}, persist=False)
    with pytest.raises(BudgetExceeded):
        await gw.call(REQ, "s1")
    assert gw.registry.mock.calls == 0 and gw.gate.ledger.count() == 0


async def test_paid_provider_without_adapter_is_free_failure(gw):
    gw.config_mgr.update(
        {"roles": {"chat.default": {"provider": "anthropic", "model": "claude-haiku-5-5"}}}, persist=False
    )
    with pytest.raises(ProviderNotReached, match="no adapter"):
        await gw.call(REQ, "s1")
    row = gw.gate.ledger.rows()[0]
    assert row["status"] == "failed" and row["provider"] == "anthropic" and row["usd"] == 0.0


async def test_unverified_price_is_refused_before_any_call(gw):
    gw.config_mgr.update(
        {"roles": {"chat.default": {"provider": "mock", "model": "groq-llama-3.3-70b"}}}, persist=False
    )
    with pytest.raises(ProviderNotReached, match="not verified"):
        await gw.call(REQ, "s1")
    assert gw.registry.mock.calls == 0


async def test_local_provider_costs_nothing_and_reserves_nothing(gw):
    gw.config_mgr.update(
        {"roles": {"stt": {"provider": "local", "model": "local-faster-whisper"}}}, persist=False
    )
    resp = await gw.call(Request(role="stt", prompt="hola", audio_seconds=12.0), "s1")
    row = gw.gate.ledger.rows()[0]
    assert (
        resp.text == "hola"
        and row["status"] == "local"
        and row["usd"] == 0.0
        and row["audio_seconds"] == 12.0
    )
    assert gw.gate.snapshot("s1").spent_session_usd == 0.0
    assert "electricity" not in {k.lower() for k in row}  # electricity is never a ledger column
