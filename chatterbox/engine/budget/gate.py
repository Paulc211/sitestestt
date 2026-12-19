"""BudgetGate: the only thing that can authorise spend.

Plain-English flow:

1. RESERVE. Before a paid call, the gate adds the call's conservative estimate to what has
   already been spent or reserved this month and this session. If either total would exceed
   its limit, it raises BudgetExceeded and no call happens. Otherwise it writes a `reserved`
   row to the ledger, inside one SQLite write transaction, so two calls racing for the last
   cent cannot both win.
2. CALL. The gateway makes the provider call.
3. SETTLE. On success the row becomes `settled` with the real cost (which may be a little
   above or below the estimate).
   RELEASE. If the call definitely never reached the provider, the row becomes `failed`,
   costs nothing and stops counting.
   HOLD. If the outcome is unknown (timeout, dropped connection, crash, unexpected error) the
   row becomes `unknown` and keeps counting at its estimate until someone reconciles it with
   real usage or a bill. Unknown is never treated as free.
4. RECOVER. On startup, any `reserved` row left by a previous process is moved to `unknown`.

Simulated (mock) spend goes through exactly the same path so Phase 1 exercises every branch.
"""

from __future__ import annotations

import datetime as dt
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any

from engine.budget.ledger import Ledger, LedgerRow
from engine.bus import EventBus
from engine.settings.config import ConfigManager

log = logging.getLogger(__name__)


class BudgetExceeded(Exception):
    def __init__(self, scope: str, limit: float, spent: float, est: float) -> None:
        self.scope, self.limit, self.spent, self.est = scope, limit, spent, est
        super().__init__(f"{scope} budget: spent {spent:.4f} + est {est:.4f} > limit {limit:.2f} USD")


@dataclass(frozen=True)
class Reservation:
    id: str
    est_usd: float
    session_id: str | None
    role: str
    provider: str
    model: str
    simulated: bool


@dataclass(frozen=True)
class BudgetSnapshot:
    monthly_usd: float
    session_usd: float
    spent_month_usd: float
    spent_session_usd: float
    remaining_month_usd: float
    remaining_session_usd: float
    in_flight_usd: float  # reserved, call in progress
    unknown_usd: float  # held at estimate, awaiting reconciliation
    unknown_rows: int
    denied_calls: int  # reservations refused by the gate since start
    count_simulated: bool
    month_start_ts: float
    exhausted: bool
    tier: str

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["note"] = "API/provider spend only; electricity is reported separately and never budgeted"
        return d


def month_window_start(reset_day: int, now: float) -> float:
    """Local-time start of the current budget month (reset_day, 00:00)."""
    n = dt.datetime.fromtimestamp(now)
    start = n.replace(day=min(reset_day, 28), hour=0, minute=0, second=0, microsecond=0)
    if start > n:
        first = start.replace(day=1) - dt.timedelta(days=1)
        start = first.replace(day=min(reset_day, 28))
    return start.timestamp()


class BudgetGate:
    def __init__(
        self,
        ledger: Ledger,
        config_mgr: ConfigManager,
        bus: EventBus | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.ledger = ledger
        self.config_mgr = config_mgr
        self.bus = bus
        self.clock = clock
        self._lock = threading.RLock()
        self._warned: set[str] = set()
        self._last_exceeded: dict[str, float] = {}
        self.denied_calls = 0

    # -- helpers --------------------------------------------------------
    @property
    def _cfg(self):
        return self.config_mgr.config.budget

    def _sim_filter(self) -> bool | None:
        # count_simulated=True: everything counts; False: only real-provider rows count.
        return None if self._cfg.count_simulated else False

    def _spent(self, session_id: str | None, con: Any | None = None) -> tuple[float, float]:
        since = month_window_start(self._cfg.reset_day, self.clock())
        month = self.ledger.sum_usd(since_ts=since, simulated=self._sim_filter(), con=con)
        sess = (
            self.ledger.sum_usd(session_id=session_id, simulated=self._sim_filter(), con=con)
            if session_id
            else 0.0
        )
        return month, sess

    def _emit(self, type_: str, **data: Any) -> None:
        if self.bus is not None and self.bus._loop is not None:
            self.bus.publish_threadsafe(type_, **data)

    # -- the four verbs -------------------------------------------------
    def reserve(
        self,
        *,
        role: str,
        provider: str,
        model: str,
        est_usd: float,
        session_id: str | None,
        simulated: bool,
    ) -> Reservation:
        cfg = self._cfg
        with self._lock:
            con = self.ledger.store.connect()
            con.execute("BEGIN IMMEDIATE")  # serialises writers across threads AND processes
            try:
                month, sess = self._spent(session_id, con)
                counts = cfg.count_simulated or not simulated
                if counts:
                    if month + est_usd > cfg.monthly_usd + 1e-9:
                        raise BudgetExceeded("month", cfg.monthly_usd, month, est_usd)
                    if session_id and sess + est_usd > cfg.session_usd + 1e-9:
                        raise BudgetExceeded("session", cfg.session_usd, sess, est_usd)
                row = LedgerRow(
                    role=role,
                    provider=provider,
                    model=model,
                    status="reserved",
                    est_usd=est_usd,
                    usd=est_usd,
                    session_id=session_id,
                    simulated=simulated,
                    ts=self.clock(),
                )
                self.ledger.insert(row, con=con)
                con.execute("COMMIT")
            except BaseException as e:
                con.execute("ROLLBACK")
                if isinstance(e, BudgetExceeded):
                    self._note_exceeded(e)
                raise
        self._check_soft(month + est_usd, sess + est_usd, session_id)
        return Reservation(row.id, est_usd, session_id, role, provider, model, simulated)

    def settle(
        self, res: Reservation, usd: float, usage: dict[str, Any] | None = None, latency_ms: int | None = None
    ) -> None:
        ok = self.ledger.set_status(
            res.id,
            "settled",
            round(usd, 8),
            latency_ms=latency_ms,
            tokens=usage,
            expect_status=("reserved", "unknown"),
        )
        if not ok:
            log.warning("settle: reservation %s not in reserved/unknown state", res.id)

    def release(self, res: Reservation, reason: str) -> None:
        """Definite pre-provider failure: the money is free again."""
        self.ledger.set_status(res.id, "failed", 0.0, note=reason, expect_status=("reserved",))

    def hold_unknown(self, res: Reservation, reason: str) -> None:
        """Outcome unknown: keep counting the estimate until reconciled."""
        self.ledger.set_status(res.id, "unknown", res.est_usd, note=reason, expect_status=("reserved",))
        self._emit("budget.unknown", id=res.id, est_usd=res.est_usd, reason=reason, role=res.role)

    def reconcile(self, row_id: str, usd: float, note: str = "reconciled") -> bool:
        """Confirm an unknown row from real usage/billing. usd=0 if the provider confirms no charge."""
        ok = self.ledger.set_status(row_id, "settled", round(usd, 8), note=note, expect_status=("unknown",))
        if ok:
            self._emit("budget.reconciled", id=row_id, usd=usd)
        return ok

    def recover(self) -> list[str]:
        """Called once at startup: reservations left by a dead process become `unknown`, never free."""
        moved: list[str] = []
        for r in self.ledger.orphaned_reservations(exclude_pid=os.getpid()):
            if self.ledger.set_status(
                r["id"],
                "unknown",
                r["est_usd"],
                note="recovered: process ended mid-call",
                expect_status=("reserved",),
            ):
                moved.append(r["id"])
        if moved:
            log.warning("budget: %d reservation(s) from a previous run held as unknown", len(moved))
            self._emit("budget.recovered", ids=moved, count=len(moved))
        return moved

    # -- reporting ------------------------------------------------------
    def snapshot(self, session_id: str | None) -> BudgetSnapshot:
        cfg = self._cfg
        month, sess = self._spent(session_id)
        since = month_window_start(cfg.reset_day, self.clock())
        con = self.ledger.store.connect()
        q = (
            "SELECT COALESCE(SUM(CASE WHEN status='reserved' THEN est_usd ELSE 0 END),0) AS inflight, "
            "COALESCE(SUM(CASE WHEN status='unknown' THEN usd ELSE 0 END),0) AS unk, "
            "SUM(status='unknown') AS unk_rows FROM spend_ledger WHERE ts >= ?"
        )
        r = con.execute(q, (since,)).fetchone()
        rem_m = max(0.0, cfg.monthly_usd - month)
        rem_s = max(0.0, cfg.session_usd - sess) if session_id else cfg.session_usd
        exhausted = rem_m <= 0 or (session_id is not None and rem_s <= 0)
        from engine.budget.governor import tier_for  # local import avoids a cycle

        tier = tier_for(
            rem_m / cfg.monthly_usd if cfg.monthly_usd else 0.0,
            rem_s / cfg.session_usd if cfg.session_usd else 0.0,
            cfg.governor,
        )
        return BudgetSnapshot(
            monthly_usd=cfg.monthly_usd,
            session_usd=cfg.session_usd,
            spent_month_usd=round(month, 8),
            spent_session_usd=round(sess, 8),
            remaining_month_usd=round(rem_m, 8),
            remaining_session_usd=round(rem_s, 8),
            in_flight_usd=round(float(r["inflight"]), 8),
            unknown_usd=round(float(r["unk"]), 8),
            unknown_rows=int(r["unk_rows"] or 0),
            denied_calls=self.denied_calls,
            count_simulated=cfg.count_simulated,
            month_start_ts=since,
            exhausted=exhausted,
            tier=tier,
        )

    # -- events ---------------------------------------------------------
    def _check_soft(self, month: float, sess: float, session_id: str | None) -> None:
        cfg = self._cfg
        for scope, spent, limit in (("month", month, cfg.monthly_usd), ("session", sess, cfg.session_usd)):
            key = f"{scope}:{session_id if scope == 'session' else month_window_start(cfg.reset_day, self.clock())}"
            if limit > 0 and spent >= cfg.soft_threshold * limit and key not in self._warned:
                self._warned.add(key)
                self._emit("budget.warning", scope=scope, spent_usd=round(spent, 6), limit_usd=limit)

    def _note_exceeded(self, e: BudgetExceeded) -> None:
        self.denied_calls += 1
        now = self.clock()
        if now - self._last_exceeded.get(e.scope, 0.0) >= 30:  # at most one event per scope per 30 s
            self._last_exceeded[e.scope] = now
            self._emit("budget.exceeded", scope=e.scope, limit_usd=e.limit, spent_usd=round(e.spent, 6))
