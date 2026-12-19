"""BudgetGate unit tests: the four verbs, recovery, month window, events."""

import datetime as dt
import time

import pytest

from engine.budget.gate import BudgetExceeded, BudgetGate, month_window_start
from engine.budget.ledger import Ledger, LedgerRow
from engine.bus import EventBus
from engine.memory.store import MemoryStore
from engine.settings.config import ConfigManager
from tests.conftest import patch_config


@pytest.fixture
def gate(config_path, tmp_path):
    cm = ConfigManager(config_path)
    store = MemoryStore(tmp_path / "g.db")
    return BudgetGate(Ledger(store), cm)


def R(gate, est=0.5, sid="s1", **kw):
    return gate.reserve(
        role="chat.default",
        provider="mock",
        model="mock-haiku",
        est_usd=est,
        session_id=sid,
        simulated=True,
        **kw,
    )


def test_reserve_settle_release_hold_reconcile(gate):
    r1 = R(gate, 0.5)
    assert gate.ledger.get(r1.id)["status"] == "reserved" and gate.snapshot("s1").in_flight_usd == 0.5
    gate.settle(r1, 0.42, usage={"input_tokens": 10, "output_tokens": 20}, latency_ms=7)
    row = gate.ledger.get(r1.id)
    assert (
        row["status"] == "settled"
        and row["usd"] == 0.42
        and row["output_tokens"] == 20
        and row["latency_ms"] == 7
    )

    r2 = R(gate, 0.3)
    gate.release(r2, "config error")
    assert gate.ledger.get(r2.id)["status"] == "failed" and gate.ledger.get(r2.id)["usd"] == 0.0

    r3 = R(gate, 0.25)
    gate.hold_unknown(r3, "timeout")
    row = gate.ledger.get(r3.id)
    assert row["status"] == "unknown" and row["usd"] == 0.25 and row["note"] == "timeout"
    snap = gate.snapshot("s1")
    assert (
        snap.spent_session_usd == pytest.approx(0.42 + 0.25)
        and snap.unknown_usd == 0.25
        and snap.unknown_rows == 1
    )

    # Unknown is not free: the estimate keeps counting until reconciled.
    with pytest.raises(BudgetExceeded):
        R(gate, 2.0 - 0.67 + 0.01)
    assert gate.reconcile(r3.id, 0.0, "provider confirmed no charge")
    assert gate.snapshot("s1").spent_session_usd == pytest.approx(0.42)
    assert not gate.reconcile(r3.id, 1.0)  # only unknown rows can be reconciled
    assert not gate.reconcile(r1.id, 1.0)


def test_settle_cannot_double_apply_and_release_only_from_reserved(gate):
    r = R(gate, 0.1)
    gate.settle(r, 0.05)
    gate.release(r, "late failure must not refund a settled row")
    assert gate.ledger.get(r.id)["status"] == "settled" and gate.ledger.get(r.id)["usd"] == 0.05
    gate.hold_unknown(r, "late timeout")
    assert gate.ledger.get(r.id)["status"] == "settled"


def test_session_and_month_limits_enforced_separately(gate):
    assert R(gate, 2.0, sid="a")  # exactly the session limit is allowed
    with pytest.raises(BudgetExceeded) as e:
        R(gate, 0.01, sid="a")
    assert e.value.scope == "session"
    for sid in "bcdefghijkl":  # 11 more sessions * 2 = 22 -> month total 24
        R(gate, 2.0, sid=sid)
    with pytest.raises(BudgetExceeded) as e:
        R(gate, 1.5, sid="m")  # 24 + 1.5 > 25
    assert e.value.scope == "month"
    assert R(gate, 1.0, sid="m")  # 24 + 1 = 25 fits
    assert gate.snapshot("m").remaining_month_usd == 0 and gate.snapshot("m").exhausted


def test_actual_above_estimate_is_recorded_and_counts(gate):
    r = R(gate, 0.1)
    gate.settle(r, 0.13)  # the model used more output than estimated
    assert gate.snapshot("s1").spent_session_usd == pytest.approx(0.13)


def test_recover_turns_orphaned_reservations_into_unknown(config_path, tmp_path):
    cm = ConfigManager(config_path)
    store = MemoryStore(tmp_path / "r.db")
    ledger = Ledger(store)
    # A reservation left by a process that died (different pid) and one from this pid (still in flight).
    ledger.insert(
        LedgerRow(
            role="chat.default",
            provider="mock",
            model="mock-haiku",
            status="reserved",
            est_usd=0.4,
            usd=0.4,
            pid=999999,
            session_id="old",
        )
    )
    mine = LedgerRow(
        role="chat.default",
        provider="mock",
        model="mock-haiku",
        status="reserved",
        est_usd=0.1,
        usd=0.1,
        session_id="cur",
    )
    ledger.insert(mine)
    bus = EventBus()
    gate = BudgetGate(ledger, cm, bus)
    moved = gate.recover()
    assert len(moved) == 1
    assert ledger.get(moved[0])["status"] == "unknown" and ledger.get(mine.id)["status"] == "reserved"
    assert gate.snapshot("old").spent_session_usd == pytest.approx(0.4)  # still counted, never freed


def test_month_window_and_old_spend_ignored(gate):
    def ts(y, m, d):
        return dt.datetime(y, m, d, 12).timestamp()

    assert dt.datetime.fromtimestamp(month_window_start(1, ts(2026, 12, 19))).date() == dt.date(2026, 12, 1)
    assert dt.datetime.fromtimestamp(month_window_start(15, ts(2026, 12, 10))).date() == dt.date(2026, 11, 15)
    assert dt.datetime.fromtimestamp(month_window_start(15, ts(2026, 12, 20))).date() == dt.date(2026, 12, 15)
    assert dt.datetime.fromtimestamp(month_window_start(28, ts(2026, 3, 1))).date() == dt.date(2026, 2, 28)

    gate.ledger.insert(
        LedgerRow(
            role="x",
            provider="mock",
            model="mock-haiku",
            status="settled",
            usd=20.0,
            ts=time.time() - 40 * 86400,
        )
    )
    assert gate.snapshot(None).spent_month_usd == 0.0  # last month's spend does not count now
    assert R(gate, 20.0, sid=None)


def test_soft_warning_and_exceeded_events(config_path, tmp_path):
    cm = ConfigManager(config_path)
    bus = EventBus()
    seen = []
    bus.subscribe("budget.*", lambda e: seen.append(e))
    import asyncio

    loop = asyncio.new_event_loop()
    bus.bind_loop(loop)
    gate = BudgetGate(Ledger(MemoryStore(tmp_path / "e.db")), cm, bus)
    R(gate, 1.7, sid="s")  # 85 % of the $2 session -> warning
    with pytest.raises(BudgetExceeded):
        R(gate, 0.5, sid="s")
    with pytest.raises(BudgetExceeded):
        R(gate, 0.5, sid="s")  # second one inside 30 s: no second event
    loop.run_until_complete(asyncio.sleep(0.01))
    types = [e.type for e in seen]
    assert types.count("budget.warning") == 1 and types.count("budget.exceeded") == 1
    loop.close()


def test_count_simulated_false_ignores_mock_spend(config_path, tmp_path):
    patch_config(config_path, {"budget": {"count_simulated": False, "session_usd": 0.01}})
    gate = BudgetGate(Ledger(MemoryStore(tmp_path / "c.db")), ConfigManager(config_path))
    for _ in range(5):
        R(gate, 0.5)  # simulated: recorded, not counted
    snap = gate.snapshot("s1")
    assert gate.ledger.count("reserved") == 5 and snap.spent_session_usd == 0.0 and not snap.count_simulated
    with pytest.raises(BudgetExceeded):
        gate.reserve(
            role="x",
            provider="anthropic",
            model="claude-haiku-5-5",
            est_usd=0.02,
            session_id="s1",
            simulated=False,
        )
