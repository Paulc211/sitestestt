"""M7: the post-session review and coaching. Built from the stored log, explains the night, mock pass only."""

from __future__ import annotations

import itertools

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from engine.coach.review import SessionData, build_exchanges
from tests.conftest import BASE, auth_headers, patch_config, recv_until, ws_connect
from tests.sim import Sim


async def _night(config_path, scenario: str = "gta_session", seed: int = 7, activity: str = "medium"):
    sim = Sim(config_path, seed=seed, activity=activity)
    await sim.start()
    await sim.play(scenario)
    res = await sim.end()
    return sim, res


def _titles(review: dict) -> set[str]:
    return {t["title"] for t in review["tips"]}


# -- it is built, stored and priced like the rest of the engine ------------------------------
async def test_review_is_built_at_session_end_stored_and_the_coaching_pass_is_a_mock(config_path):
    sim, res = await _night(config_path)
    card = res["review"]
    assert card and card["session"] == res["id"]
    assert {"entertaining", "natural", "verdict", "lead", "bids", "bids_missed", "dead_air_s"} <= set(card)
    coach = sim.engine.coach
    stored = coach.stored(res["id"])
    assert stored is not None and stored["scorecard"]["verdict"] == card["verdict"]
    assert stored["version"] == 1 and stored["exchanges"] > 0
    # One call on the `coaching` role: mock provider, priced, ledgered, and nothing from it in the review.
    mp = stored["model_pass"]
    assert mp["ran"] is True and mp["mock"] is True and mp["usd"] > 0
    con = sim.engine.store.connect()
    ledger = con.execute("SELECT provider, status FROM spend_ledger WHERE role='coaching'").fetchall()
    assert len(ledger) == 1 and ledger[0]["provider"] == "mock" and ledger[0]["status"] == "settled"
    assert "nothing shown from it" in mp["note"]
    assert "No model read the lines" in stored["method"]
    # Rebuilding from the same log gives the same findings (deterministic) and one more mock call.
    again = await coach.get(res["id"], rebuild=True)
    assert again["scorecard"] == stored["scorecard"] and again["tips"] == stored["tips"]
    assert con.execute("SELECT COUNT(*) FROM spend_ledger WHERE role='coaching'").fetchone()[0] == 2
    sim.close()


async def test_budget_zero_still_produces_the_review(config_path):
    patch_config(config_path, {"budget": {"monthly_usd": 0.0, "session_usd": 0.0}})
    sim, res = await _night(config_path)
    r = sim.engine.coach.stored(res["id"])
    assert r is not None and r["highlights"] and r["tips"]
    assert r["model_pass"]["ran"] is False and r["model_pass"]["reason"].startswith("budget")
    assert "review complete" in r["model_pass"]["note"]
    sim.close()


async def test_review_can_be_turned_off_and_built_later_on_demand(config_path):
    patch_config(config_path, {"coach": {"review_on_end": False}})
    sim, res = await _night(config_path)
    assert res["review"] is None and sim.engine.coach.stored(res["id"]) is None
    assert (
        not sim.engine.store.connect().execute("SELECT 1 FROM spend_ledger WHERE role='coaching'").fetchall()
    )
    r = await sim.engine.coach.get(res["id"])  # first read builds and stores it
    assert sim.engine.coach.stored(res["id"]) is not None and r["scorecard"]["messages"] > 0
    sim.close()


# -- it explains the night ----------------------------------------------------------------------
async def test_review_explains_what_worked_what_fell_flat_and_why(config_path):
    sim, res = await _night(config_path)
    r = sim.engine.coach.stored(res["id"])
    card, flat, tips = r["scorecard"], r["flat"], r["tips"]
    # Drivers: who made the room, in shares that add up.
    d = r["drivers"]
    assert (
        abs(d["you"]["share"] + d["game"]["share"] + d["audience"]["share"] - 1.0) < 0.005
    )  # rounded shares
    assert (
        card["lead"] in ("you", "game", "audience")
        and card["lead"] in card["verdict"].lower()
        or "carried" in card["verdict"]
    )
    # Highlights quote the exchange and say why it worked, spread over the night.
    assert 2 <= len(r["highlights"]) <= 4
    for h in r["highlights"]:
        assert h["lines"] and h["why"] and h["cause_text"] and h["at"]
    ts = [h["t"] for h in r["highlights"]]
    assert all(b - a >= 45 for a, b in itertools.pairwise(ts))
    # The away stretch: he said two minutes and was gone five.
    away = flat["away"]
    assert away and away["promised_min"] == 2 and away["gone_s"] >= 300 and away["over_by_s"] >= 180
    assert all(dd["away"] for dd in flat["dead_air"]), "the only quiet was while he was away"
    assert card["dead_air_s"] == 0 and card["dead_air_stretches"] == 0
    # Bids: the story at 0:38 hit a full room (the opening plus the Elegy clash were already at the cap).
    assert card["bids"] >= 6 and card["bids_missed"] >= 1
    story = next((m for m in flat["missed_bids"] if "cousin" in m["text"]), None)
    assert story is not None and story["why_kind"] == "cap" and "8/min" in story["why"]
    assert flat["talked_over"] == []  # he waited after his questions
    # Tips are specific, evidenced, few, and never ask for volume.
    assert 1 <= len(tips) <= 5
    for t in tips:
        assert t["title"] and t["detail"] and isinstance(t["evidence"], list)
        assert "more messages" not in t["detail"].lower() and "more reactions" not in t["detail"].lower()
    assert "Come back when you said you would" in _titles(r)
    assert "They heard what you promised" in _titles(r)  # the Lester promise from memory, not kept
    assert any("night" in m["text"] or m["kind"] == "promise" for m in r["remembers"])
    assert any(m["kind"] == "promise" and m["kept"] is False for m in r["remembers"])
    sim.close()


async def test_rough_night_is_told_apart_from_a_good_one(config_path):
    """Same engine, two nights: a talked-over question, crashes in a row, long quiet, an ignored nudge."""
    good, res1 = await _night(config_path, "gta_session", seed=7)
    g = good.engine.coach.stored(res1["id"])
    good.close()
    rough, res2 = await _night(config_path, "rough_night", seed=7)
    r = rough.engine.coach.stored(res2["id"])
    flat, card = r["flat"], r["scorecard"]
    assert card["entertaining"] < g["scorecard"]["entertaining"]
    assert card["natural"] < g["scorecard"]["natural"]
    assert flat["count"] > g["flat"]["count"]
    # The question he talked over at 0:20.
    assert len(flat["talked_over"]) == 1
    to = flat["talked_over"][0]
    assert to["at"] == "0:20" and to["gap_s"] == 5 and "never mind" in to["next"]
    # Four crashes in a row with nobody narrating.
    runs = [x for x in flat["repetition"] if x["trigger"] == "crash"]
    assert runs and runs[0]["count"] >= 3
    # Dead air while he was there (no "brb" said), and the nudge he never answered.
    dead = [dd for dd in flat["dead_air"] if not dd["away"]]
    assert len(dead) >= 2 and sum(dd["seconds"] for dd in dead) >= 400 and flat["away"] is None
    assert flat["unanswered_nudges"] and flat["unanswered_nudges"][0]["at"] >= "10:"
    titles = _titles(r)
    assert "Wait after a question" in titles and "Fill the quiet" in titles
    wait = next(t for t in r["tips"] if t["title"] == "Wait after a question")
    assert wait["evidence"][0]["at"] == "0:20" and "5 s later" in wait["evidence"][0]["text"]
    assert r["tips"][0]["title"] == "Wait after a question"  # highest priority first
    # Trend: the rough night is compared with the good one.
    tr = r["trend"]
    assert len(tr["previous"]) == 1 and tr["previous"][0]["session_id"] == res1["id"]
    assert tr["delta"]["entertaining"] < 0 and tr["delta"]["dead air s"] > 0
    rough.close()


async def test_conversation_is_measured_from_threads_not_volume(config_path):
    sim, res = await _night(config_path)
    r = sim.engine.coach.stored(res["id"])
    data = SessionData(sim.engine.store, res["id"])
    ex = build_exchanges(data)
    assert sum(len(e.msgs) for e in ex) == r["scorecard"]["messages"]
    for e in ex:
        assert e.conversational == (e.depth >= 2 or e.cross > 0 or e.you_answered)
        if "stance" in e.texture:
            assert e.conversational and e.cross >= 1, "a clash is two voices talking to each other"
        assert 0.0 <= e.score <= 1.0
        if e.cause == "game":
            assert e.cause_t is not None and 0 <= e.t - e.cause_t <= 20
    n = r["natural"]
    assert n["conversational_messages"] <= n["messages"] and 0 < n["share"] < 1
    assert n["best"] and n["best"]["exchanges"] and n["best"]["summary"]
    assert n["worst"] is None or n["worst"]["summary"]
    # A big night in lines is not a "natural" night: the share, not the count, is the score.
    assert r["scorecard"]["natural"] == round(100 * n["share"])
    sim.close()


async def test_chemistry_names_pairs_and_notes_each_persona(config_path):
    patch_config(config_path, {"cast": {"overrides": {"quiet_ray": {"enabled": False}}}})
    sim, res = await _night(config_path)
    ch = sim.engine.coach.stored(res["id"])["chemistry"]
    assert {p["persona_id"] for p in ch["personas"]} == {p.id for p in sim.engine.cast}
    ray = next(p for p in ch["personas"] if p["persona_id"] == "quiet_ray")
    assert ray["enabled"] is False and ray["messages"] == 0 and ray["note"] == "muted all night"
    strengths = [p["strength"] for p in ch["pairs"]]
    assert strengths == sorted(strengths, reverse=True)
    assert any(p["topics"] for p in ch["pairs"]), "a stance clash shows as a pair that argued"
    for p in ch["pairs"]:
        assert p["a_handle"] and p["b_handle"] and p["replies"] + p["together"] > 0
    assert all("quiet_ray" not in (nc["a_handle"], nc["b_handle"]) for nc in ch["never_crossed"])
    sim.close()


async def test_moments_get_their_reaction_score_from_the_exchange(config_path):
    sim, res = await _night(config_path)
    rows = (
        sim.engine.store.connect()
        .execute(
            "SELECT kind, reaction_score FROM moments WHERE session_id=? AND marked_by='director'",
            (res["id"],),
        )
        .fetchall()
    )
    assert rows and all(0 < r["reaction_score"] <= 1 for r in rows)
    sim.close()


async def test_live_session_gets_a_so_far_review_that_is_not_stored(config_path):
    sim = Sim(config_path, seed=7)
    await sim.start()
    await sim.play(until=200)
    sid = sim.engine.sessions.current_id
    r = await sim.engine.coach.get(sid)
    assert r["state"] == "live" and r["scorecard"]["messages"] > 0
    assert sim.engine.coach.stored(sid) is None
    await sim.end()
    assert sim.engine.coach.stored(sid) is not None
    sim.close()


async def test_chat_rows_record_the_kind_of_line(config_path):
    sim1, _ = await _night(config_path, seed=7)
    sim1.close()
    sim2, res = await _night(config_path, seed=11)
    con = sim2.engine.store.connect()
    kinds = {
        r[0] for r in con.execute("SELECT DISTINCT kind FROM chat_messages WHERE session_id=?", (res["id"],))
    }
    assert {"bank", "opening", "memory"} <= kinds
    mem = con.execute(
        "SELECT COUNT(*) FROM chat_messages WHERE session_id=? AND kind='memory' AND memory_id IS NOT NULL",
        (res["id"],),
    ).fetchone()[0]
    assert mem >= 1
    r = sim2.engine.coach.stored(res["id"])
    assert any("memory" in h["texture"] for h in r["highlights"]) or any(
        p["memories"] for p in r["chemistry"]["personas"]
    )
    sim2.close()


# -- API --------------------------------------------------------------------------------------
def test_review_api(config_path):
    from engine.app import create_app

    with TestClient(create_app(config_path), base_url=BASE) as c:
        h = auth_headers(c)
        assert c.get("/api/review").status_code == 200  # the live session, so far
        with ws_connect(c) as ws:
            for text in (
                "yo chat we're live",
                "chat should I take the Elegy?",
                "ok taking it",
                "crashed into the pole",
            ):
                ws.send_json({"type": "say", "text": text})
                recv_until(ws, "chat.message")
        sid = c.get("/api/session").json()["id"]
        ended = c.post("/api/session/end", headers=h).json()
        assert ended["review"]["session"] == sid and ended["review"]["model_pass"]["mock"] is True
        r = c.get(f"/api/review/{sid}").json()
        assert r["session_id"] == sid and r["scorecard"]["messages"] >= 1 and "tips" in r
        md = c.get(f"/api/review/{sid}?format=md")
        assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown")
        assert md.text.startswith("# Review:") and "## Next stream" in md.text and "mock" in md.text
        assert c.get("/api/review").json()["session_id"] == sid
        assert c.get("/api/review/nope").status_code == 404
        assert c.post(f"/api/review/{sid}/rebuild").status_code == 401
        assert c.post(f"/api/review/{sid}/rebuild", headers=h).json()["session_id"] == sid
        tr = c.get("/api/review/trend").json()
        assert tr["session_id"] == sid and tr["previous"] == []
        assert c.get("/api/sessions").json()[0]["id"] == sid


def test_coach_config_validates(config_path):
    from engine.settings.config import ConfigManager

    cm = ConfigManager(config_path)
    assert cm.config.coach.bin_s == 60 and cm.config.coach.model_pass is True
    with pytest.raises((ValidationError, ValueError)):
        cm.update({"coach": {"bin_s": 5}}, persist=False)
    cm.update({"coach": {"tips": 3}}, persist=False)
    assert cm.config.coach.tips == 3
