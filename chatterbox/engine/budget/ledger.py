"""Spend ledger: the single record of API/provider spend.

Row lifecycle (driven by the BudgetGate):

    reserved  --settle-->  settled      (provider answered; usd = actual)
    reserved  --release->  failed       (definitely never reached the provider; usd = 0, never counts)
    reserved  --hold----->  unknown     (timeout / connection lost / crash; usd = estimate, still counts)
    unknown   --reconcile-> settled     (usage or billing confirmed later)
    local                               (on-device work; usd = 0; electricity is NOT recorded here)

Electricity and other non-API costs never enter this table.
"""

from __future__ import annotations

import os
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from engine.memory.store import MemoryStore

COUNTING_STATUSES = ("reserved", "settled", "unknown")


@dataclass
class LedgerRow:
    role: str
    provider: str
    model: str
    status: str = "settled"  # reserved | settled | unknown | failed | local
    est_usd: float = 0.0
    usd: float = 0.0
    session_id: str | None = None
    input_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    audio_seconds: float = 0.0
    latency_ms: int | None = None
    simulated: bool = True
    note: str | None = None
    pid: int = field(default_factory=os.getpid)
    ts: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


class Ledger:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    # -- writes -------------------------------------------------------
    def insert(self, row: LedgerRow, con: Any | None = None) -> str:
        (con or self.store.connect()).execute(
            """INSERT INTO spend_ledger (id, session_id, ts, role, provider, model, status, est_usd, usd,
               input_tokens, cached_tokens, cache_write_tokens, output_tokens, audio_seconds, latency_ms,
               simulated, pid, updated_ts, note)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                row.id,
                row.session_id,
                row.ts,
                row.role,
                row.provider,
                row.model,
                row.status,
                row.est_usd,
                row.usd,
                row.input_tokens,
                row.cached_tokens,
                row.cache_write_tokens,
                row.output_tokens,
                row.audio_seconds,
                row.latency_ms,
                1 if row.simulated else 0,
                row.pid,
                row.ts,
                row.note,
            ),
        )
        return row.id

    def set_status(
        self,
        row_id: str,
        status: str,
        usd: float,
        *,
        note: str | None = None,
        latency_ms: int | None = None,
        tokens: dict[str, Any] | None = None,
        expect_status: tuple[str, ...] | None = None,
    ) -> bool:
        """Move a row to a new status. Returns False if the row was not in `expect_status`."""
        t = tokens or {}
        sql = (
            "UPDATE spend_ledger SET status=?, usd=?, updated_ts=?, note=COALESCE(?, note), "
            "latency_ms=COALESCE(?, latency_ms), input_tokens=COALESCE(?, input_tokens), "
            "cached_tokens=COALESCE(?, cached_tokens), cache_write_tokens=COALESCE(?, cache_write_tokens), "
            "output_tokens=COALESCE(?, output_tokens), audio_seconds=COALESCE(?, audio_seconds) WHERE id=?"
        )
        args: list[Any] = [
            status,
            usd,
            time.time(),
            note,
            latency_ms,
            t.get("input_tokens"),
            t.get("cached_tokens"),
            t.get("cache_write_tokens"),
            t.get("output_tokens"),
            t.get("audio_seconds"),
            row_id,
        ]
        if expect_status:
            sql += " AND status IN (" + ",".join("?" * len(expect_status)) + ")"
            args.extend(expect_status)
        cur = self.store.connect().execute(sql, args)
        return cur.rowcount == 1

    # -- reads --------------------------------------------------------
    def get(self, row_id: str) -> dict[str, Any] | None:
        r = self.store.connect().execute("SELECT * FROM spend_ledger WHERE id=?", (row_id,)).fetchone()
        return dict(r) if r else None

    def rows(self, status: str | None = None, limit: int = 200, session_id: str | None = None) -> list[dict]:
        sql, args = "SELECT * FROM spend_ledger WHERE 1=1", []
        if status:
            sql += " AND status=?"
            args.append(status)
        if session_id:
            sql += " AND session_id=?"
            args.append(session_id)
        sql += " ORDER BY ts DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.store.connect().execute(sql, args).fetchall()]

    def sum_usd(
        self,
        since_ts: float = 0.0,
        session_id: str | None = None,
        simulated: bool | None = None,
        con: Any | None = None,
    ) -> float:
        """Sum of spend that counts: settled at actual, reserved and unknown at their estimate, failed at 0."""
        sql = (
            "SELECT COALESCE(SUM(CASE WHEN status='reserved' THEN est_usd ELSE usd END),0) AS s "
            "FROM spend_ledger WHERE ts >= ? AND status IN ('reserved','settled','unknown')"
        )
        args: list[object] = [since_ts]
        if session_id is not None:
            sql += " AND session_id = ?"
            args.append(session_id)
        if simulated is not None:
            sql += " AND simulated = ?"
            args.append(1 if simulated else 0)
        return round(float((con or self.store.connect()).execute(sql, args).fetchone()["s"]), 8)

    def count(self, status: str | None = None) -> int:
        if status:
            return int(
                self.store.connect()
                .execute("SELECT COUNT(*) AS c FROM spend_ledger WHERE status=?", (status,))
                .fetchone()["c"]
            )
        return int(self.store.connect().execute("SELECT COUNT(*) AS c FROM spend_ledger").fetchone()["c"])

    def orphaned_reservations(self, exclude_pid: int | None = None) -> list[dict[str, Any]]:
        """Reserved rows left by a process that is no longer running this gate."""
        sql, args = "SELECT * FROM spend_ledger WHERE status='reserved'", []
        if exclude_pid is not None:
            sql += " AND (pid IS NULL OR pid != ?)"
            args.append(exclude_pid)
        return [dict(r) for r in self.store.connect().execute(sql, args).fetchall()]
