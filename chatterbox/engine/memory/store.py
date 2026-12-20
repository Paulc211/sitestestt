"""SQLite access. One connection per thread via a small factory; schema applied idempotently."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import ClassVar

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

EXPECTED_TABLES = {
    "sessions",
    "transcript_segments",
    "chat_messages",
    "events",
    "facts",
    "jokes",
    "moments",
    "relationships",
    "persona_state",
    "memories",
    "reviews",
    "spend_ledger",
    "settings_log",
    "transcript_fts",
    "chat_fts",
}


class MemoryStore:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._local = threading.local()
        with self.connect() as con:
            con.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            self._migrate(con)

    # Columns added after M1. CREATE IF NOT EXISTS does not add columns to an existing table.
    _ADDED_COLUMNS: ClassVar[dict[str, dict[str, str]]] = {
        "spend_ledger": {"pid": "INTEGER", "updated_ts": "REAL", "note": "TEXT"},
        # M4: conversation threads. reply_to = chat_messages.id this answers; addressed_to = persona id
        # or "streamer"; key_moment = kind when the Director promoted the beat.
        "chat_messages": {
            "reply_to": "INTEGER",
            "addressed_to": "TEXT",
            "key_moment": "TEXT",
            "topic": "TEXT",
            # M7: what kind of line it was and which memory it brought up, so the review can tell a
            # callback or a clash from a plain reaction.
            "kind": "TEXT",
            "memory_id": "INTEGER",
        },
        # M5: session lifecycle (live | paused | ended), pause bookkeeping, title and end summary.
        "sessions": {
            "state": "TEXT",
            "title": "TEXT",
            "paused_at": "REAL",
            "paused_s": "REAL DEFAULT 0",
            "ended_reason": "TEXT",
            "summary": "TEXT",
            # M6
            "night": "INTEGER",
            "consolidated_at": "REAL",
        },
        # M6: room context on moments (lore phrasing) and relationship history.
        "moments": {"kind": "TEXT", "place": "TEXT", "car": "TEXT"},
        "relationships": {
            "note": "TEXT",
            "interactions": "INTEGER DEFAULT 0",
            "shared_nights": "INTEGER DEFAULT 0",
            "last_session": "TEXT",
        },
    }

    def _migrate(self, con: sqlite3.Connection) -> None:
        for table, cols in self._ADDED_COLUMNS.items():
            have = {r["name"] for r in con.execute(f"PRAGMA table_info({table})")}
            for name, typ in cols.items():
                if name not in have:
                    con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")

    def connect(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys = ON")
            con.execute("PRAGMA busy_timeout = 3000")
            self._local.con = con
        return con

    def tables(self) -> set[str]:
        rows = (
            self.connect().execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')").fetchall()
        )
        return {r["name"] for r in rows}

    def missing_tables(self) -> set[str]:
        return EXPECTED_TABLES - self.tables()

    def close(self) -> None:
        con = getattr(self._local, "con", None)
        if con is not None:
            con.close()
            self._local.con = None
