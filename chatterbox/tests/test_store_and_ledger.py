import time

from engine.budget.ledger import Ledger, LedgerRow
from engine.memory.store import EXPECTED_TABLES, MemoryStore


def test_schema_creates_every_table_and_is_idempotent(tmp_path):
    store = MemoryStore(tmp_path / "t.db")
    assert store.missing_tables() == set()
    MemoryStore(tmp_path / "t.db")  # second open must not fail or duplicate
    assert EXPECTED_TABLES <= store.tables()


def test_fts_indexes_follow_inserts(tmp_path):
    store = MemoryStore(tmp_path / "t.db")
    con = store.connect()
    con.execute("INSERT INTO sessions (id, started_at) VALUES ('s1', ?)", (time.time(),))
    con.execute(
        "INSERT INTO transcript_segments (session_id, ts, text, source) VALUES ('s1', ?, 'bro the wall again', 'typed')",
        (time.time(),),
    )
    hit = con.execute("SELECT rowid FROM transcript_fts WHERE transcript_fts MATCH 'wall'").fetchall()
    assert len(hit) == 1


def test_ledger_sums_only_api_spend_and_counts_reservations_at_estimate(tmp_path):
    ledger = Ledger(MemoryStore(tmp_path / "t.db"))
    now = time.time()
    ledger.insert(
        LedgerRow(
            role="chat.default", provider="mock", model="mock-haiku", usd=0.10, est_usd=0.10, session_id="s1"
        )
    )
    ledger.insert(
        LedgerRow(
            role="chat.keymoment",
            provider="mock",
            model="mock-sonnet",
            status="reserved",
            est_usd=0.05,
            session_id="s1",
        )
    )
    ledger.insert(
        LedgerRow(
            role="vision", provider="mock", model="mock-vision", status="failed", est_usd=9.0, session_id="s1"
        )
    )
    ledger.insert(
        LedgerRow(
            role="chat.default",
            provider="mock",
            model="mock-haiku",
            usd=1.00,
            est_usd=1.00,
            session_id="s2",
            ts=now - 10_000,
        )
    )
    assert ledger.count() == 4
    assert ledger.sum_usd(session_id="s1") == 0.15  # settled 0.10 + reserved 0.05, failed excluded
    assert ledger.sum_usd(since_ts=now - 1) == 0.15
    assert ledger.sum_usd() == 1.15


def test_ledger_has_no_place_for_electricity(tmp_path):
    cols = {r[1] for r in MemoryStore(tmp_path / "t.db").connect().execute("PRAGMA table_info(spend_ledger)")}
    assert "electricity" not in cols and "kwh" not in cols
    assert {"usd", "est_usd", "simulated", "provider", "model"} <= cols
