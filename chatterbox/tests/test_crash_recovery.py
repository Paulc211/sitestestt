"""A process that dies mid-call leaves a reservation. The next start must hold it as unknown, never free it."""

import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from engine.budget.ledger import Ledger
from engine.memory.store import MemoryStore
from tests.conftest import BASE, ROOT, auth_headers, patch_config, recv_until, ws_connect

_CRASH = """
import os, sys
sys.path.insert(0, {root!r})
from engine.budget.gate import BudgetGate
from engine.budget.ledger import Ledger
from engine.memory.store import MemoryStore
from engine.settings.config import ConfigManager
gate = BudgetGate(Ledger(MemoryStore({db!r})), ConfigManager({cfg!r}))
r = gate.reserve(role="chat.default", provider="mock", model="mock-haiku", est_usd=0.75, session_id="crashed", simulated=True)
print(r.id, flush=True)
os._exit(1)   # simulated hard crash while the provider call is in flight: no settle, no cleanup
"""


def test_crash_during_request_then_restart(config_path, tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    db = data / "chatterbox.db"
    MemoryStore(db).close()
    code = _CRASH.format(root=str(ROOT), db=str(db), cfg=str(config_path))
    p = subprocess.run(
        [sys.executable, "-c", code], check=False, capture_output=True, text=True, cwd=str(ROOT), timeout=60
    )
    assert p.returncode == 1
    rid = p.stdout.strip()
    assert Ledger(MemoryStore(db)).get(rid)["status"] == "reserved"

    # Restart the engine on the same data dir.
    from engine.app import create_app

    monkeypatch.setenv("CHATTERBOX_DATA_DIR", str(data))
    with TestClient(create_app(config_path), base_url=BASE) as c:
        st = c.get("/api/status").json()
        row = c.get("/api/ledger?status=unknown").json()[0]
        assert st["recovered_reservations"] == 1 and row["id"] == rid and row["usd"] == 0.75
        assert "recovered" in row["note"]
        assert st["budget"]["spent_month_usd"] == pytest.approx(0.75)  # still counts against the month
        assert st["budget"]["spent_session_usd"] == 0.0  # new session, fresh session budget
        types = [e["type"] for e in c.get("/api/events").json()]
        assert "budget.recovered" in types

        # Reconcile once the provider's usage page is checked: here, it was never billed.
        r = c.post(
            f"/api/ledger/{rid}/reconcile",
            json={"usd": 0, "note": "provider dashboard: no charge"},
            headers=auth_headers(c),
        )
        assert r.status_code == 200 and r.json()["status"] == "settled"
        assert c.get("/api/status").json()["budget"]["spent_month_usd"] == 0.0
        assert (
            c.post(f"/api/ledger/{rid}/reconcile", json={"usd": 1}, headers=auth_headers(c)).status_code
            == 409
        )


def test_spend_survives_restart_and_session_is_recovered(config_path, tmp_path, monkeypatch):
    """A restart brings the open session back, paused, with its spend; ending it and starting
    another resets the per-session budget while the month keeps counting."""
    from engine.app import create_app

    monkeypatch.setenv("CHATTERBOX_DATA_DIR", str(tmp_path / "d"))
    patch_config(config_path, {"director": {"activity": "low"}})  # one speaker per event: one ledger row
    with TestClient(create_app(config_path), base_url=BASE) as c:
        with ws_connect(c) as ws:
            ws.send_json({"type": "say", "text": "crashed into the wall, first run"})
            recv_until(ws, "chat.message")
        before = c.get("/api/budget").json()
        assert before["spent_month_usd"] > 0 and before["spent_session_usd"] == before["spent_month_usd"]

    with TestClient(create_app(config_path), base_url=BASE) as c:
        st = c.get("/api/status").json()
        assert st["session"]["state"] == "paused" and st["session"]["recovered"] is True
        after = c.get("/api/budget").json()
        assert after["spent_month_usd"] == pytest.approx(before["spent_month_usd"])
        assert after["spent_session_usd"] == pytest.approx(
            before["spent_session_usd"]
        )  # same session, same spend
        assert after["unknown_rows"] == 0 and st["recovered_reservations"] == 0
        ended = c.post("/api/session/end", headers=auth_headers(c)).json()
        # Ending runs the memory pass: one simulated call on the `memory` role, ledgered like any other.
        assert ended["memory"]["model_pass"]["ran"] is True and ended["memory"]["model_pass"]["mock"] is True
        pass_usd = ended["memory"]["model_pass"]["usd"]
        assert pass_usd > 0
        ledger = c.get("/api/ledger").json()
        assert any(r["role"] == "memory" and r["provider"] == "mock" for r in ledger)
        # M7: and the review's coaching pass, the same way (mock, priced, ledgered, nothing shown from it).
        assert ended["review"]["model_pass"]["ran"] is True and ended["review"]["model_pass"]["mock"] is True
        pass_usd += ended["review"]["model_pass"]["usd"]
        assert any(r["role"] == "coaching" and r["provider"] == "mock" for r in ledger)
        c.post("/api/session/start", headers=auth_headers(c))
        fresh = c.get("/api/budget").json()
        assert fresh["spent_session_usd"] == 0.0 and fresh["spent_month_usd"] == pytest.approx(
            before["spent_month_usd"] + pass_usd, rel=1e-3
        )
