"""With the budget exhausted (or zero) the whole mock session keeps working on local banter."""

import pytest
from fastapi.testclient import TestClient

from tests.conftest import BASE, auth_headers, collect_until, patch_config, recv_until, ws_connect


@pytest.mark.parametrize("budget", [{"monthly_usd": 0}, {"session_usd": 0}])
def test_zero_budget_session_keeps_working(config_path, budget):
    from engine.app import create_app

    patch_config(config_path, {"budget": budget})
    with TestClient(create_app(config_path), base_url=BASE) as c:
        st = c.get("/api/status").json()
        assert st["budget"]["exhausted"] is True and st["budget"]["tier"] == "silent"
        replies = 0
        with ws_connect(c) as ws:
            for i in range(5):
                ws.send_json({"type": "say", "text": f"I crashed into the wall again {i}"})
                for ev in collect_until(ws, "chat.message"):
                    if ev["type"] == "chat.message":
                        replies += 1
                        msg = ev
                        assert (
                            msg["data"]["source"] == "banter"
                            and msg["data"]["text"]
                            and msg["data"]["usd"] == 0
                        )
                        assert msg["data"]["reason"] == "tier: silent"
            # Nothing was attempted against a provider, nothing was spent, nothing is stuck.
            assert c.get("/api/ledger").json() == []
            st = c.get("/api/status").json()
            assert st["chat"]["provider_replies"] == 0 and st["chat"]["local_replies"] >= replies >= 5
            assert st["budget"]["spent_month_usd"] == 0 and st["budget"]["spent_session_usd"] == 0
            # Everything else still works: config, sessions, events, status over WS.
            assert (
                c.put(
                    "/api/config", json={"director": {"activity": "low"}}, headers=auth_headers(c)
                ).status_code
                == 200
            )
            assert c.post("/api/session/new", json={}, headers=auth_headers(c)).status_code == 200
            ws.send_json({"type": "status"})
            assert recv_until(ws, "status")["data"]["budget"]["exhausted"] is True


def test_budget_runs_out_mid_session_and_degrades_once(config_path):
    from engine.app import create_app

    # Room for exactly one mock call: the limit is 1.1x the estimate of one call, and a settled call
    # costs well under its estimate, so the second reservation must be refused.
    from engine.providers.base import estimate_tokens
    from engine.providers.pricing import PricingTable

    est = (
        PricingTable()
        .get("mock-haiku")
        .estimate(estimate_tokens("You are GhostOfTony.") + estimate_tokens("crashed into the wall 0"), 60)
    )
    patch_config(
        config_path, {"budget": {"session_usd": round(est * 1.1, 9)}, "director": {"time_scale": 0.0}}
    )
    with TestClient(create_app(config_path), base_url=BASE) as c:
        with ws_connect(c) as ws:
            for i in range(6):
                ws.send_json({"type": "say", "text": f"crashed into the wall {i}"})
                recv_until(ws, "speech.final")
        # replies run in background tasks; wait until the chat log stops growing
        import time as _t

        n = -1
        for _ in range(50):
            rows = c.get("/api/chat?n=100").json()
            if len(rows) == n:
                break
            n = len(rows)
            _t.sleep(0.05)
        sources = [r["source"] for r in rows]
        assert len(sources) >= 6 and sources[0] == "llm:mock" and all(s == "banter" for s in sources[1:])
        events = [e["type"] for e in c.get("/api/events?n=500").json()]
        assert events.count("budget.exceeded") == 1  # one event, not one per refusal
        st = c.get("/api/status").json()
        # A few micro-cents remain, less than one call's estimate: the gate refuses, the show goes on.
        assert 0 <= st["budget"]["remaining_session_usd"] < est
        assert st["budget"]["spent_session_usd"] <= est * 1.1 and st["budget"]["denied_calls"] >= 5


def test_budget_restored_by_config_change_without_restart(config_path):
    from engine.app import create_app

    # activity low: one speaker per event, so the second beat's message is the one we read
    patch_config(config_path, {"budget": {"monthly_usd": 0}, "director": {"activity": "low"}})
    with TestClient(create_app(config_path), base_url=BASE) as c, ws_connect(c) as ws:
        ws.send_json({"type": "say", "text": "crashed into the wall"})
        assert recv_until(ws, "chat.message")["data"]["source"] == "banter"
        c.put("/api/config", json={"budget": {"monthly_usd": 25}}, headers=auth_headers(c))
        ws.send_json({"type": "say", "text": "crashed into the pole"})
        assert recv_until(ws, "chat.message")["data"]["source"] == "llm:mock"
