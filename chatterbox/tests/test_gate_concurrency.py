"""Race conditions: concurrent tasks, threads and processes can never overspend the budget."""

import asyncio
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from engine.budget.gate import BudgetExceeded, BudgetGate
from engine.budget.ledger import Ledger
from engine.memory.store import MemoryStore
from engine.providers.base import Request
from engine.providers.gateway import ProviderGateway
from engine.providers.mock import MockChatProvider
from engine.providers.pricing import PricingTable
from engine.providers.registry import ProviderRegistry
from engine.settings.config import ConfigManager
from tests.conftest import ROOT, patch_config


def test_threads_racing_for_the_last_cent(config_path, tmp_path):
    patch_config(config_path, {"budget": {"monthly_usd": 1.00, "session_usd": 1.00}})
    gate = BudgetGate(Ledger(MemoryStore(tmp_path / "t.db")), ConfigManager(config_path))
    ok, denied = [], []

    def worker(_):
        for _ in range(40):
            try:
                ok.append(
                    gate.reserve(
                        role="chat.default",
                        provider="mock",
                        model="mock-haiku",
                        est_usd=0.01,
                        session_id="s",
                        simulated=True,
                    )
                )
            except BudgetExceeded:
                denied.append(1)

    with ThreadPoolExecutor(16) as ex:
        list(ex.map(worker, range(16)))
    assert len(ok) == 100 and len(denied) == 540
    assert gate.ledger.sum_usd() == pytest.approx(1.00)


async def test_async_gateway_calls_near_the_limit(config_path, tmp_path):
    patch_config(config_path, {"budget": {"monthly_usd": 25, "session_usd": 0.001}})
    cm = ConfigManager(config_path)
    gate = BudgetGate(Ledger(MemoryStore(tmp_path / "a.db")), cm)
    gw = ProviderGateway(ProviderRegistry(MockChatProvider(latency_s=0.003)), PricingTable(), gate, cm)
    req = Request(
        role="chat.default", prompt="what was that", system="You are a chatter.", max_output_tokens=60
    )
    limit = cm.config.budget.session_usd
    peak = 0.0

    async def one():
        nonlocal peak
        try:
            await gw.call(req, "s")
            peak = max(peak, gate.ledger.sum_usd(session_id="s"))
            return "ok"
        except BudgetExceeded:
            return "denied"

    results = await asyncio.gather(*(one() for _ in range(300)))
    assert results.count("ok") >= 20 and results.count("denied") > 0
    assert peak <= limit + 1e-9
    assert gate.ledger.sum_usd(session_id="s") <= limit + 1e-9
    assert gate.ledger.count("reserved") == 0  # every reservation ended in exactly one final state
    assert gate.ledger.count("settled") == results.count("ok")


async def test_concurrent_timeouts_each_keep_their_own_reservation(config_path, tmp_path):
    patch_config(config_path, {"budget": {"call_timeout_s": 0.05}})
    cm = ConfigManager(config_path)
    gate = BudgetGate(Ledger(MemoryStore(tmp_path / "to.db")), cm)
    mock = MockChatProvider()
    gw = ProviderGateway(ProviderRegistry(mock), PricingTable(), gate, cm)
    for _ in range(5):
        mock.hang(1.0)
    req = Request(role="chat.default", prompt="x", max_output_tokens=60)
    results = await asyncio.gather(*(gw.call(req, "s") for _ in range(5)), return_exceptions=True)
    assert all(isinstance(r, Exception) for r in results)
    assert gate.ledger.count("unknown") == 5 and gate.ledger.count("reserved") == 0
    assert gate.snapshot("s").unknown_usd == pytest.approx(5 * gate.ledger.rows()[0]["est_usd"])


_PROC = """
import os, sys
sys.path.insert(0, {root!r})
from engine.budget.gate import BudgetGate, BudgetExceeded
from engine.budget.ledger import Ledger
from engine.memory.store import MemoryStore
from engine.settings.config import ConfigManager
gate = BudgetGate(Ledger(MemoryStore({db!r})), ConfigManager({cfg!r}))
n = 0
for _ in range(60):
    try:
        gate.reserve(role="chat.default", provider="mock", model="mock-haiku", est_usd=0.01, session_id="p", simulated=True)
        n += 1
    except BudgetExceeded:
        pass
print(n)
"""


def test_processes_racing_share_one_budget(config_path, tmp_path):
    """Four engine processes against one database: SQLite's write lock serialises the reservations."""
    patch_config(config_path, {"budget": {"monthly_usd": 0.50, "session_usd": 0.50}})
    db = tmp_path / "multi.db"
    MemoryStore(db).close()
    code = _PROC.format(root=str(ROOT), db=str(db), cfg=str(config_path))
    procs = [
        subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, cwd=str(ROOT))
        for _ in range(4)
    ]
    counts = [int(p.communicate(timeout=60)[0].strip().splitlines()[-1]) for p in procs]
    assert all(p.returncode == 0 for p in procs)
    assert sum(counts) == 50  # 0.50 / 0.01, never more
    assert Ledger(MemoryStore(db)).sum_usd() == pytest.approx(0.50)
