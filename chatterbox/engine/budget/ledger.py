"""Spend ledger: the single record of API/provider spend.

M1 provides the table, inserts and sums. M2 adds reservation/settlement and the
BudgetGate on top. Electricity and other non-API costs never enter this table.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from engine.memory.store import MemoryStore


@dataclass
class LedgerRow:
    role: str
    provider: str
    model: str
    status: str = "settled"  # reserved | settled | failed | local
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
    ts: float = field(default_factory=time.time)
    id: str = field(default_factory=lambda: uuid.uuid4().hex)


class Ledger:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    def insert(self, row: LedgerRow) -> str:
        self.store.connect().execute(
            """INSERT INTO spend_ledger (id, session_id, ts, role, provider, model, status, est_usd, usd,
               input_tokens, cached_tokens, cache_write_tokens, output_tokens, audio_seconds, latency_ms, simulated)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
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
            ),
        )
        return row.id

    def sum_usd(
        self, since_ts: float = 0.0, session_id: str | None = None, simulated: bool | None = None
    ) -> float:
        """Sum of spend. Reserved rows count at their estimate so a pending call is never free."""
        sql = "SELECT COALESCE(SUM(CASE WHEN status='reserved' THEN est_usd ELSE usd END),0) AS s FROM spend_ledger WHERE ts >= ? AND status != 'failed'"
        args: list[object] = [since_ts]
        if session_id is not None:
            sql += " AND session_id = ?"
            args.append(session_id)
        if simulated is not None:
            sql += " AND simulated = ?"
            args.append(1 if simulated else 0)
        return round(float(self.store.connect().execute(sql, args).fetchone()["s"]), 6)

    def count(self) -> int:
        return int(self.store.connect().execute("SELECT COUNT(*) AS c FROM spend_ledger").fetchone()["c"])
